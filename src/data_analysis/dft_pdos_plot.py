"""Artifact-backed CP2K PDOS normalization and plotting operation."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import shutil
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from .artifact_store import load_artifact_record, register_derived_artifact, resolve_artifact_path
from .cp2k_pdos import PARSER_VERSION
from .dft_provenance import create_dft_analysis_run_from_project
from .dft_readers import read_dft_file
from .figure_plotting import (
    apply_axis_metadata,
    configure_legend,
    create_fixed_figure,
    export_figure,
    resolve_figure_width,
    style_axes,
)
from .figure_preflight import preflight_figure, write_preflight_report
from .figure_style import default_style_path, load_style_profile, publication_style
from .inventory import _cp2k_task_family_evidence, registered_batch_files


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _atomic_json_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


class _PdosOperationJournal:
    """Append-only per-run lifecycle record with path/hash reconciliation."""

    def __init__(self, project_root: Path, output_dir: Path):
        self.root = project_root
        self.output_dir = output_dir
        self.path = project_root / "registry" / "operations" / f"pdos-{output_dir.name}.json"
        self.created_at = datetime.now(timezone.utc).isoformat()

    def _registered_artifacts(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        registry = self.root / "registry" / "artifacts"
        if not registry.is_dir():
            return records
        for record_path in sorted(registry.glob("*.json")):
            try:
                record = json.loads(record_path.read_text(encoding="utf-8"))
                relative = record.get("stored_relative_path") or record.get("relative_path")
                if not relative:
                    continue
                file_path = (self.root / str(relative)).resolve()
                file_path.relative_to(self.output_dir.resolve())
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            present = file_path.is_file()
            actual_sha = _sha256(file_path) if present else None
            records.append({
                "artifact_id": record.get("artifact_id"),
                "relative_path": str(relative),
                "registered_sha256": record.get("sha256"),
                "file_present": present,
                "actual_sha256": actual_sha,
                "hash_matches": bool(present and actual_sha == record.get("sha256")),
            })
        return records

    def start(self) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=False)
        _atomic_json_write(self.path, {
            "schema_version": "1.0.0",
            "operation_id": "dft.pdos.plot",
            "run_id": self.output_dir.name,
            "status": "staging",
            "created_at": self.created_at,
            "output_directory": self.output_dir.relative_to(self.root).as_posix(),
            "registered_artifacts": [],
            "append_only_registry_policy": "Existing Artifact records/events are never deleted during compensation.",
        })

    def commit(self, result: dict[str, Any]) -> None:
        registered = self._registered_artifacts()
        if any(not item["file_present"] or not item["hash_matches"] for item in registered):
            raise RuntimeError("PDOS operation cannot commit: a registered Artifact is missing or has a hash mismatch")
        analysis = result.get("result", {})
        _atomic_json_write(self.path, {
            "schema_version": "1.0.0",
            "operation_id": "dft.pdos.plot",
            "run_id": self.output_dir.name,
            "status": "committed",
            "created_at": self.created_at,
            "committed_at": datetime.now(timezone.utc).isoformat(),
            "output_directory": self.output_dir.relative_to(self.root).as_posix(),
            "registered_artifacts": registered,
            "analysis_run_id": analysis.get("analysis_run_id"),
            "analysis_run_path": analysis.get("analysis_run_path"),
        })

    def fail(self, error: BaseException) -> None:
        registered = self._registered_artifacts()
        # Once an Artifact points into this directory, keep every output byte in
        # place. Before the first registration, remove the uncommitted directory.
        if registered:
            status = "partial_failed"
        else:
            status = "failed_cleaned"
            shutil.rmtree(self.output_dir, ignore_errors=True)
        _atomic_json_write(self.path, {
            "schema_version": "1.0.0",
            "operation_id": "dft.pdos.plot",
            "run_id": self.output_dir.name,
            "status": status,
            "created_at": self.created_at,
            "failed_at": datetime.now(timezone.utc).isoformat(),
            "output_directory": self.output_dir.relative_to(self.root).as_posix(),
            "error_type": type(error).__name__,
            "error": str(error),
            "registered_artifacts": registered,
            "append_only_registry_policy": "Registered records/events and all referenced files are preserved; a retry receives a new run directory.",
        })


def _resolve_calculation_family(
    root: Path,
    pdos_record: dict[str, Any],
    pdos_path: Path,
    requested_family: str | None,
) -> tuple[str, dict[str, Any], str | None]:
    """Resolve a task family from a same-intake, project-name-matched CP2K input."""
    if requested_family is not None and requested_family not in {"ground_state_dft", "xas_tdp"}:
        raise ValueError("calculation_family must be ground_state_dft or xas_tdp")
    matched: list[tuple[dict[str, Any], dict[str, Any]]] = []
    blocked_inputs: list[dict[str, Any]] = []
    batch_id = pdos_record.get("batch_id")
    registry = root / "registry" / "artifacts"
    if batch_id and registry.is_dir():
        for record_path in sorted(registry.glob("*.json")):
            try:
                candidate = json.loads(record_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if candidate.get("batch_id") != batch_id or candidate.get("format_id") != "cp2k_input":
                continue
            evidence = (candidate.get("format") or {}).get("calculation_family_evidence") or {}
            project_name = str(evidence.get("project_name") or "").strip()
            candidate_id = str(candidate.get("artifact_id") or "")
            # An input Artifact with no usable project identity cannot safely be
            # dismissed as unrelated to this PDOS source.
            if not project_name:
                blocked_inputs.append({
                    "input_artifact_id": candidate_id or record_path.stem,
                    "reason": evidence.get("reason") or "cp2k_input_project_name_evidence_missing",
                })
                continue
            filename = pdos_path.name
            if not (
                filename == f"{project_name}.pdos"
                or filename.startswith(project_name + "-")
                or filename.startswith(project_name + "_")
            ):
                continue
            if not candidate_id:
                blocked_inputs.append({
                    "input_artifact_id": record_path.stem,
                    "reason": "cp2k_input_artifact_id_missing",
                })
                continue
            if evidence.get("reason") == "cp2k_input_contains_unresolved_include":
                blocked_inputs.append({
                    "input_artifact_id": candidate_id,
                    "reason": "cp2k_input_contains_unresolved_include",
                })
                continue
            try:
                input_path = resolve_artifact_path(root, candidate_id)
                verified_sha = _sha256(input_path)
            except (OSError, ValueError, KeyError) as exc:
                blocked_inputs.append({
                    "input_artifact_id": candidate_id,
                    "reason": f"linked_cp2k_input_unreadable:{type(exc).__name__}",
                })
                continue
            expected_artifact_sha = str(candidate.get("sha256", "")).lower()
            expected_evidence_sha = str(evidence.get("source_sha256", "")).lower()
            if (
                verified_sha.lower() != expected_artifact_sha
                or verified_sha.lower() != expected_evidence_sha
            ):
                blocked_inputs.append({
                    "input_artifact_id": candidate_id,
                    "reason": "linked_cp2k_input_sha256_mismatch",
                })
                continue
            try:
                if not batch_id:
                    raise ValueError("linked_cp2k_input_batch_id_missing")
                batch_root, batch_files = registered_batch_files(root, str(batch_id))
                verified_evidence = _cp2k_task_family_evidence(
                    input_path,
                    batch_root=batch_root,
                    batch_files=batch_files,
                )
                if str(verified_evidence.get("source_sha256") or "").lower() != verified_sha.lower():
                    raise ValueError("linked_cp2k_input_evidence_sha256_mismatch")
                stored_evidence_sha = str(evidence.get("source_sha256") or "").lower()
                if stored_evidence_sha and stored_evidence_sha != verified_sha.lower():
                    raise ValueError("registered_cp2k_input_evidence_sha256_mismatch")
                if verified_evidence.get("reason") == "cp2k_input_contains_unresolved_include":
                    blocked_inputs.append({
                        "input_artifact_id": candidate_id,
                        "reason": "cp2k_input_contains_unresolved_include",
                    })
                    continue
                if verified_evidence.get("reason") in {
                    "cp2k_input_include_path_untrusted",
                    "cp2k_input_include_symlink_refused",
                    "cp2k_input_include_not_registered_in_batch",
                    "cp2k_input_registered_batch_sha256_mismatch",
                    "cp2k_input_include_cycle",
                    "cp2k_input_include_depth_exceeded",
                    "cp2k_input_unresolved_preprocessor_variable",
                }:
                    blocked_inputs.append({
                        "input_artifact_id": candidate_id,
                        "reason": str(verified_evidence["reason"]),
                    })
                    continue
                if (
                    evidence.get("calculation_family") not in {None, "unknown"}
                    and verified_evidence.get("calculation_family") != evidence.get("calculation_family")
                ):
                    raise ValueError("registered_cp2k_input_family_evidence_changed")
            except (OSError, ValueError, KeyError) as exc:
                blocked_inputs.append({
                    "input_artifact_id": candidate_id,
                    "reason": f"linked_cp2k_input_unreadable:{type(exc).__name__}:{exc}",
                })
                continue
            matched.append((candidate, verified_evidence))

    if blocked_inputs:
        details = "; ".join(
            f"{item['input_artifact_id']}:{item['reason']}" for item in blocked_inputs
        )
        raise ValueError(
            "same-intake CP2K input evidence is unresolved or unverifiable "
            f"({details}); caller calculation_family assertions cannot override it"
        )

    if len(matched) > 1:
        linked = {
            "evidence_type": "ambiguous_registered_cp2k_inputs",
            "input_artifact_ids": [item[0]["artifact_id"] for item in matched],
            "source_file_name": pdos_path.name,
        }
        if requested_family is None:
            return "unknown", linked, None
        detected = {item[1].get("calculation_family") for item in matched}
        if "xas_tdp" in detected:
            raise ValueError("linked CP2K input evidence identifies XAS_TDP; it cannot be overridden as ground-state PDOS")
        family = requested_family
        return family, {
            **linked,
            "evidence_type": "caller_assertion_with_ambiguous_input_links",
            "calculation_family": family,
            "underlying_input_evidence": [item[1] for item in matched],
        }, None

    if len(matched) == 1:
        candidate, evidence = matched[0]
        detected_family = str(evidence.get("calculation_family") or "unknown")
        artifact_id = str(candidate["artifact_id"])
        linked = {
            "evidence_type": "registered_cp2k_input_artifact",
            "input_artifact_id": artifact_id,
            "input_artifact_sha256": candidate.get("sha256"),
            "input_file_name": candidate.get("original_name"),
            "calculation_family": detected_family,
            "classification": evidence.get("classification"),
            "method": evidence.get("method"),
            "source_locator": evidence.get("source_locator"),
            "source_file_name": evidence.get("source_file_name"),
            "source_sha256": evidence.get("source_sha256"),
            "project_name": evidence.get("project_name"),
            "included_source_files": evidence.get("included_source_files", []),
            "preprocessor_variables": evidence.get("preprocessor_variables", []),
            "reason": evidence.get("reason"),
        }
        if detected_family == "xas_tdp" and requested_family == "ground_state_dft":
            raise ValueError("linked CP2K input proves XAS_TDP; ground-state PDOS override is rejected")
        if requested_family is not None and detected_family not in {"unknown", requested_family}:
            raise ValueError(
                f"explicit calculation_family={requested_family!r} conflicts with linked input family {detected_family!r}"
            )
        if requested_family is not None and detected_family == "unknown":
            return requested_family, {
                "evidence_type": "caller_assertion_over_inconclusive_input",
                "calculation_family": requested_family,
                "parameter": "calculation_family",
                "source_locator": {"kind": "caller_assertion"},
                "underlying_input_evidence": linked,
            }, artifact_id
        return detected_family, linked, artifact_id

    if requested_family is not None:
        return requested_family, {
            "evidence_type": "explicit_call_parameter",
            "calculation_family": requested_family,
            "parameter": "calculation_family",
            "source_locator": {"kind": "caller_assertion"},
        }, None
    return "unknown", {
        "evidence_type": "no_verifiable_task_family_evidence",
        "calculation_family": "unknown",
        "source_locator": None,
        "reason": "No same-intake CP2K input Artifact was associated with this PDOS Artifact.",
    }, None


def _resolve_absolute_alignment_safety(
    datasets: Sequence[dict[str, Any]],
    energy_reference: str,
    *,
    allow_unaligned_absolute: bool,
    potential_alignment_provenance: dict[str, Any] | None,
) -> dict[str, Any]:
    # Only linked, hash-verified CP2K input Artifact IDs can prove that sources
    # share one calculation reference. Caller-provided labels are descriptive
    # provenance and must never authorize automatic absolute-axis overlay.
    references = [item.get("calculation_reference_id") for item in datasets]
    caller_references = [item.get("caller_calculation_reference_id") for item in datasets]
    unique_references = set(references)
    evidence = {
        "calculation_reference_ids": references,
        "reference_basis": "hash_verified_cp2k_input_artifact_ids",
        "caller_calculation_reference_ids": caller_references,
    }
    if energy_reference != "absolute" or len(datasets) <= 1:
        return {
            "mode": "not_required",
            "reason": "single input or non-absolute axis",
            **evidence,
        }
    if len(unique_references) == 1 and None not in unique_references:
        return {
            "mode": "same_verified_calculation_input",
            **evidence,
        }
    if potential_alignment_provenance is not None:
        method = str(potential_alignment_provenance.get("method") or "").strip()
        description = str(potential_alignment_provenance.get("description") or "").strip()
        locator = str(potential_alignment_provenance.get("evidence_locator") or "").strip()
        if not (method and description and locator):
            raise ValueError(
                "potential_alignment_provenance requires method, description, and evidence_locator"
            )
        return {
            "mode": "caller_supplied_potential_alignment_provenance",
            **evidence,
            "provenance": {
                "method": method,
                "description": description,
                "evidence_locator": locator,
            },
        }
    if allow_unaligned_absolute:
        return {
            "mode": "explicit_unaligned_absolute_opt_in",
            **evidence,
            "caller_parameter": "allow_unaligned_absolute",
            "scientific_alignment_claim": False,
        }
    raise ValueError(
        "absolute energy axes from different or unidentified calculations cannot be overlaid; "
        "supply potential_alignment_provenance or explicitly set allow_unaligned_absolute=True"
    )


def _energy_value(record: dict[str, Any] | None) -> float | None:
    if not record:
        return None
    value = record.get("value_ev")
    return float(value) if isinstance(value, (int, float)) else None


def _can_convert_to_fermi(dataset: dict[str, Any]) -> bool:
    reference = dataset.get("energy_reference")
    if reference == "E_minus_Efermi":
        return True
    if _energy_value(dataset.get("fermi_energy")) is None:
        return False
    if reference == "absolute":
        return True
    zero = (dataset.get("energy_zero_label") or "").upper().replace(" ", "")
    return (
        ("HOCO" in zero)
        and _energy_value(dataset.get("hoco_energy")) is not None
    )


def _convert_energy_axis(dataset: dict[str, Any], target: str) -> list[float]:
    values = [float(value) for value in dataset["energy_values_ev"]]
    reference = dataset.get("energy_reference")
    fermi = _energy_value(dataset.get("fermi_energy"))
    hoco = _energy_value(dataset.get("hoco_energy"))
    zero = (dataset.get("energy_zero_label") or "").upper().replace(" ", "")

    if target == "E_minus_Efermi":
        if reference == "E_minus_Efermi":
            return values
        if reference == "absolute" and fermi is not None:
            return [value - fermi for value in values]
        if "HOCO" in zero and fermi is not None and hoco is not None:
            return [value - (fermi - hoco) for value in values]
        raise ValueError(
            f"cannot align {dataset.get('source_file_name')} to E-E(Fermi): "
            "the source does not provide a compatible energy zero and Fermi/HOCO metadata"
        )

    if target == "absolute":
        if reference == "absolute":
            return values
        if reference == "E_minus_Efermi" and fermi is not None:
            return [value + fermi for value in values]
        if "HOCO" in zero and hoco is not None:
            return [value + hoco for value in values]
        raise ValueError(
            f"cannot recover an absolute energy axis for {dataset.get('source_file_name')}"
        )

    if target == "source":
        return values
    raise ValueError(f"unsupported target energy reference: {target}")


def _resolve_energy_reference(datasets: Sequence[dict[str, Any]], requested: str) -> tuple[str, str]:
    if requested not in {"auto", "absolute", "E_minus_Efermi"}:
        raise ValueError("energy_reference must be auto, absolute, or E_minus_Efermi")
    if requested == "E_minus_Efermi":
        if not all(_can_convert_to_fermi(item) for item in datasets):
            raise ValueError("E-E(Fermi) alignment requires a declared Fermi reference or both Fermi and HOCO energies for every input")
        return "E_minus_Efermi", "All inputs were converted to E-E(Fermi) using source-declared metadata."

    if requested == "absolute":
        for item in datasets:
            _convert_energy_axis(item, "absolute")
        return "absolute", "All inputs were converted to an absolute Kohn-Sham energy axis using source-declared metadata."

    if all(_can_convert_to_fermi(item) for item in datasets):
        return "E_minus_Efermi", "Automatic alignment selected E-E(Fermi) because every input has sufficient source metadata."
    if all(item.get("energy_reference") == "absolute" for item in datasets):
        return "absolute", "Automatic alignment retained absolute Kohn-Sham energies; no vacuum/electrostatic-potential alignment is implied."
    if len(datasets) == 1:
        item = datasets[0]
        zero = item.get("energy_zero_label")
        if item.get("energy_reference") == "E_minus_Efermi":
            return "E_minus_Efermi", "The single source explicitly declares an E(Fermi)-relative energy axis."
        if item.get("energy_reference") == "absolute":
            return "absolute", "The single source contains absolute Kohn-Sham eigenvalues."
        return "source", f"The single source energy zero is preserved without reinterpretation: {zero or 'unknown'}."
    first_signature = (
        datasets[0].get("energy_reference"),
        datasets[0].get("energy_zero_label"),
    )
    same_explicit_hoco_zero = bool(first_signature[1]) and "HOCO" in str(first_signature[1]).upper()
    if (first_signature[0] != "unknown" or same_explicit_hoco_zero) and all(
        (item.get("energy_reference"), item.get("energy_zero_label")) == first_signature
        for item in datasets
    ):
        return "source", "All inputs explicitly declare the same source energy reference; source axes are preserved."
    raise ValueError(
        "automatic energy alignment refused: input files have incompatible or unknown energy zeros; "
        "choose an explicit compatible reference only when source metadata supports the conversion"
    )


def _label_for_dataset(dataset: dict[str, Any], artifact_id: str) -> str:
    scope = dataset.get("scope", {})
    parts = [artifact_id]
    if scope.get("kind_name"):
        parts.append(f"kind {scope['kind_name']}")
    if scope.get("kind_index") is not None:
        parts.append(f"k{scope['kind_index']}")
    if scope.get("list_index") is not None:
        parts.append(f"list{scope['list_index']}")
    spin = dataset.get("spin_channel")
    if spin and spin != "unknown":
        parts.append(spin)
    return " / ".join(parts)


def _run_cp2k_pdos_plot_impl(
    *,
    project_root: str | Path,
    artifact_ids: Sequence[str],
    projection_selectors: Sequence[str] | None = None,
    spin_channels: Sequence[str] | None = None,
    energy_reference: str = "auto",
    width_class: str = "auto",
    width_selection_reason: str | None = None,
    export_mode: str = "draft",
    calculation_family: str | None = None,
    calculation_reference_id: str | None = None,
    allow_unaligned_absolute: bool = False,
    potential_alignment_provenance: dict[str, Any] | None = None,
    _output_dir: Path,
    _journal_path: str,
) -> dict[str, Any]:
    """Normalize registered CP2K PDOS Artifacts and export a provenance-linked figure."""
    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(root)
    source_ids = list(dict.fromkeys(str(item) for item in artifact_ids))
    if not source_ids or len(source_ids) > 12:
        raise ValueError("one to twelve registered PDOS Artifact IDs are required")
    if export_mode not in {"draft", "publication"}:
        raise ValueError("export_mode must be draft or publication")

    datasets: list[dict[str, Any]] = []
    artifact_records: list[dict[str, Any]] = []
    for artifact_id in source_ids:
        record = load_artifact_record(root, artifact_id)
        if record.get("format_id") != "cp2k_pdos":
            raise ValueError(
                f"Artifact {artifact_id} format_id is {record.get('format_id')!r}, expected 'cp2k_pdos'"
            )
        source_path = resolve_artifact_path(root, artifact_id)
        result = read_dft_file(
            source_path,
            format_id="cp2k_pdos",
            reader_id="cp2k-pdos-native",
        )
        if result.get("status") != "parsed":
            raise ValueError(
                f"CP2K PDOS parse failed for Artifact {artifact_id}: "
                f"{result.get('error') or result.get('status')}"
            )
        expected_hash = str(record.get("sha256", "")).lower()
        reader_hash = str(result.get("source_sha256", "")).lower()
        parser_hash = str(result.get("data", {}).get("source_sha256", "")).lower()
        if reader_hash != expected_hash or parser_hash != expected_hash:
            raise ValueError(f"source Artifact SHA-256 changed during PDOS parsing: {artifact_id}")
        resolved_family, family_evidence, linked_input_artifact_id = _resolve_calculation_family(
            root, record, source_path, calculation_family
        )
        if resolved_family == "xas_tdp":
            raise ValueError(
                f"Artifact {artifact_id} is associated with XAS_TDP; excitation energies are not ground-state Kohn-Sham energies"
            )
        if resolved_family != "ground_state_dft":
            raise ValueError(
                f"Artifact {artifact_id} task family is unknown; refusing to plot an unverified energy axis"
            )
        dataset = dict(result["data"])
        dataset["calculation_family"] = resolved_family
        dataset["calculation_family_evidence"] = family_evidence
        dataset["source_energy_reference"] = dataset.get("source_energy_reference") or dataset.get("energy_reference")
        dataset["energy_reference"] = dataset["source_energy_reference"]
        dataset["energy_reference_assurance"] = (
            dataset.get("energy_reference_assurance")
            if dataset.get("energy_reference_assurance") != "task_family_unverified"
            else "verified_ground_state_task_family"
        )
        dataset["energy_values_ev"] = dataset.get("energy_values_candidate_ev")
        if dataset.get("format_variant") == "state_resolved":
            candidate_energies = dataset.get("energy_values_candidate_ev") or []
            for index, state in enumerate(dataset.get("state_records", [])):
                state["energy_ev"] = candidate_energies[index] if index < len(candidate_energies) else None
        dataset["calculation_reference_id"] = linked_input_artifact_id
        dataset["caller_calculation_reference_id"] = calculation_reference_id
        dataset["artifact_id"] = artifact_id
        dataset["artifact_sha256"] = record["sha256"]
        datasets.append(dataset)
        artifact_records.append(record)

    requested_spins = {str(item).strip().upper() for item in (spin_channels or []) if str(item).strip()}
    if not requested_spins.issubset({"ALPHA", "BETA"}):
        raise ValueError("spin_channels may contain only ALPHA and/or BETA")
    excluded_artifact_ids: list[str] = []
    if requested_spins:
        if any(item.get("spin_channel") == "unknown" for item in datasets):
            raise ValueError("cannot apply an ALPHA/BETA filter while an input Artifact has an unknown spin channel")
        selected_pairs = [
            (dataset, record) for dataset, record in zip(datasets, artifact_records)
            if dataset.get("spin_channel") in requested_spins
        ]
        excluded_artifact_ids = [
            dataset["artifact_id"] for dataset in datasets
            if dataset.get("spin_channel") not in requested_spins
        ]
        datasets = [item[0] for item in selected_pairs]
        artifact_records = [item[1] for item in selected_pairs]
        if not datasets:
            raise ValueError(f"no supplied PDOS Artifacts match spin channel(s) {sorted(requested_spins)}")
        source_ids = [item["artifact_id"] for item in datasets]

    # Task-family input Artifacts are first-class provenance parents, not just
    # opaque metadata embedded in the Manifest.
    lineage_artifact_ids = list(source_ids)
    calculation_input_artifact_ids: list[str] = []
    for dataset in datasets:
        evidence = dataset.get("calculation_family_evidence") or {}
        input_artifact_id = evidence.get("input_artifact_id")
        if input_artifact_id:
            input_artifact_id = str(input_artifact_id)
            if input_artifact_id not in calculation_input_artifact_ids:
                calculation_input_artifact_ids.append(input_artifact_id)
            if input_artifact_id not in lineage_artifact_ids:
                lineage_artifact_ids.append(input_artifact_id)

    if any(item.get("energy_unit") != "eV" or not isinstance(item.get("energy_values_ev"), list) for item in datasets):
        raise ValueError("plotting requires an explicit supported eV or Hartree energy unit in every CP2K PDOS source; no unit is guessed")

    variants = {item["format_variant"] for item in datasets}
    if len(variants) != 1:
        raise ValueError("state-resolved MO weights and broadened curve densities cannot be plotted on one y-axis")
    projection_units = {
        projection.get("projection_unit")
        for item in datasets
        for projection in item.get("projections", [])
    }
    if len(projection_units) != 1:
        raise ValueError(f"input files have incompatible projection units: {sorted(str(x) for x in projection_units)}")
    projection_unit = next(iter(projection_units))
    energy_axis_reference, reference_reason = _resolve_energy_reference(datasets, energy_reference)
    alignment_decision = _resolve_absolute_alignment_safety(
        datasets,
        energy_axis_reference,
        allow_unaligned_absolute=allow_unaligned_absolute,
        potential_alignment_provenance=potential_alignment_provenance,
    )

    requested = [str(item).strip().casefold() for item in (projection_selectors or []) if str(item).strip()]
    if len(requested) != len(set(requested)):
        raise ValueError("projection_selectors contains duplicate labels")
    if not requested:
        available_by_dataset = []
        for dataset in datasets:
            labels = {
                projection["orbital"]
                for projection in dataset["projections"]
                if not projection.get("is_kind_total")
            }
            if not labels and any(item.get("is_kind_total") for item in dataset["projections"]):
                labels = {"total"}
            available_by_dataset.append(labels)
        common_labels = set.intersection(*available_by_dataset) if available_by_dataset else set()
        if not common_labels:
            raise ValueError("PDOS inputs have no common default projection columns; request an explicit selector")
        requested = sorted(common_labels)

    plot_series: list[dict[str, Any]] = []
    for dataset in datasets:
        axes_values = _convert_energy_axis(dataset, energy_axis_reference)
        for selector in requested:
            matches = [
                projection for projection in dataset["projections"]
                if (
                    projection["orbital"].casefold() == selector
                    or (
                        selector in {"s", "p", "d", "f"}
                        and projection["orbital"].casefold().startswith(selector)
                        and projection["orbital"].casefold() != "total"
                    )
                )
            ]
            if not matches:
                raise ValueError(
                    f"projection {selector!r} is missing from {dataset['source_file_name']}; "
                    "no cross-file column substitution is performed"
                )
            for projection in matches:
                plot_series.append({
                    "artifact_id": dataset["artifact_id"],
                    "source_file_name": dataset["source_file_name"],
                    "label": f"{_label_for_dataset(dataset, dataset['artifact_id'])} / {projection['column_label']}",
                    "projection": projection["column_label"],
                    "projection_selector": selector,
                    "kind_name": dataset.get("scope", {}).get("kind_name"),
                    "kind_index": dataset.get("scope", {}).get("kind_index"),
                    "list_index": dataset.get("scope", {}).get("list_index"),
                    "spin_channel": dataset.get("spin_channel", "unknown"),
                    "format_variant": dataset["format_variant"],
                    "energy_values_ev": axes_values,
                    "values": projection["values"],
                    "projection_unit": projection["projection_unit"],
                    "source_projection_unit": projection["source_projection_unit"],
                    "projection_normalization_scale": projection["normalization_scale"],
                    "source_column_index": projection["column_index"],
                    "source_locator": projection["source_locator"],
                })

    profile = load_style_profile()
    output_dir = _output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    normalized_path = output_dir / "normalized_pdos.json"
    normalized_dataset = {
        "schema_version": "1.0.0",
        "dataset_type": "normalized_cp2k_pdos",
        "operation_id": "dft.pdos.plot",
        "lineage_artifact_ids": lineage_artifact_ids,
        "operation_version": "1.0.0",
        "source_artifacts": [
            {
                "artifact_id": item["artifact_id"],
                "sha256": item["artifact_sha256"],
                "source_file_name": item["source_file_name"],
                "format_variant": item["format_variant"],
                "spin_channel": item["spin_channel"],
                "scope": item["scope"],
                "calculation_family": item.get("calculation_family"),
                "calculation_family_evidence": item.get("calculation_family_evidence"),
                "calculation_reference_id": item.get("calculation_reference_id"),
                "caller_calculation_reference_id": item.get("caller_calculation_reference_id"),
            }
            for item in datasets
        ],
        "excluded_artifact_ids": excluded_artifact_ids,
        "source_datasets": [
            {
                "artifact_id": item["artifact_id"],
                "sha256": item["artifact_sha256"],
                "source_file_name": item["source_file_name"],
                "format_variant": item["format_variant"],
                "energy_unit_source": item["energy_unit_source"],
                "energy_normalization_scale_to_ev": item["energy_normalization_scale_to_ev"],
                "energy_values_source": item["energy_values_source"],
                "energy_reference": item["energy_reference"],
                "energy_reference_assurance": item["energy_reference_assurance"],
                "energy_zero_label": item["energy_zero_label"],
                "fermi_energy": item["fermi_energy"],
                "hoco_energy": item["hoco_energy"],
                "spin_channel": item["spin_channel"],
                "scope": item["scope"],
                "row_count": item["row_count"],
                "state_records": item["state_records"],
                "source_header": item["source_header"],
                "calculation_family": item.get("calculation_family"),
                "calculation_family_evidence": item.get("calculation_family_evidence"),
                "calculation_reference_id": item.get("calculation_reference_id"),
                "caller_calculation_reference_id": item.get("caller_calculation_reference_id"),
            }
            for item in datasets
        ],
        "energy": {
            "unit": "eV",
            "reference": energy_axis_reference,
            "reference_reason": reference_reason,
            "alignment_decision": alignment_decision,
            "fermi_zero": 0.0 if energy_axis_reference == "E_minus_Efermi" else None,
        },
        "calculation_family_evidence": [
            {
                "artifact_id": item["artifact_id"],
                "calculation_family": item.get("calculation_family"),
                "evidence": item.get("calculation_family_evidence"),
                "calculation_reference_id": item.get("calculation_reference_id"),
                "caller_calculation_reference_id": item.get("caller_calculation_reference_id"),
            }
            for item in datasets
        ],
        "projection_unit": projection_unit,
        "projections": plot_series,
        "assumptions": [
            "Projection columns retain the CP2K source labels and are not remapped to inferred atomic orbitals.",
            "Only files with explicitly compatible energy references are combined.",
            "Ground-state Kohn-Sham plotting requires verified CP2K input evidence or an explicit caller assertion.",
            "Absolute axes from distinct/unidentified calculations are not overlaid without potential-alignment provenance or an explicit recorded opt-in.",
            "A successful parse or figure preflight is not a scientific-QC approval.",
        ],
        "warnings": list(dict.fromkeys(
            warning for dataset in datasets for warning in dataset.get("warnings", [])
        )),
        "limitations": list(dict.fromkeys(
            limitation for dataset in datasets for limitation in dataset.get("limitations", [])
        )),
    }
    normalized_path.write_text(
        json.dumps(normalized_dataset, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )

    source_locators = [
        {
            "artifact_id": item["artifact_id"],
            "sha256": item["artifact_sha256"],
            "stored_relative_path": record.get("stored_relative_path") or record.get("relative_path"),
        }
        for item, record in zip(datasets, artifact_records)
    ]
    y_label = "PDOS" if datasets[0]["format_variant"] == "broadened_curve" else "MO projection weight"
    axis_metadata = [{
        "x": {"label": "Energy", "unit": "eV"},
        "y": {"label": y_label, "unit": projection_unit},
    }]

    width_decision = resolve_figure_width(
        profile,
        width_class=width_class,
        selection_reason=width_selection_reason,
        series_count=max(1, len(plot_series)),
        panel_count=1,
        legend_mode="inside",
        axis_labels=["Energy (eV)", y_label],
    )
    width_cm = float(width_decision["width_cm"])
    height_cm = 6.5 if len(plot_series) <= 6 else 8.0
    figure_id = "FIG-PDOS-" + uuid.uuid4().hex[:12].upper()
    try:
        from matplotlib import pyplot as plt
        with publication_style(profile) as font_info:
            fig, ax = create_fixed_figure(
                width_cm, height_cm, profile, width_decision=width_decision
            )
            try:
                for series in plot_series:
                    ax.plot(
                        series["energy_values_ev"],
                        series["values"],
                        linewidth=0.8,
                        label=series["label"],
                    )

                fermi_lines: list[dict[str, Any]] = []
                if energy_axis_reference == "E_minus_Efermi":
                    ax.axvline(0.0, linestyle="--", linewidth=0.7, label="E(Fermi)")
                    fermi_lines.append({"x": 0.0, "unit": "eV", "reference": "E_minus_Efermi"})
                elif energy_axis_reference == "absolute":
                    for dataset in datasets:
                        value = _energy_value(dataset.get("fermi_energy"))
                        if value is not None:
                            fermi_lines.append({
                                "artifact_id": dataset["artifact_id"],
                                "x": value,
                                "unit": "eV",
                                "reference": "absolute",
                            })
                    distinct = sorted({round(item["x"], 8) for item in fermi_lines})
                    if len(distinct) == 1:
                        ax.axvline(distinct[0], linestyle="--", linewidth=0.7, label="E(Fermi)")
                    elif len(distinct) > 1:
                        for index, value in enumerate(distinct, start=1):
                            ax.axvline(value, linestyle="--", linewidth=0.6, label=f"E(Fermi) {index}")
                elif energy_axis_reference == "source":
                    for dataset in datasets:
                        fermi = _energy_value(dataset.get("fermi_energy"))
                        hoco = _energy_value(dataset.get("hoco_energy"))
                        zero = (dataset.get("energy_zero_label") or "").upper()
                        if fermi is None:
                            continue
                        position = (
                            fermi - hoco
                            if "HOCO" in zero and hoco is not None
                            else 0.0
                            if dataset.get("energy_reference") == "E_minus_Efermi"
                            else fermi
                            if dataset.get("energy_reference") == "absolute"
                            else None
                        )
                        if position is not None:
                            ax.axvline(position, linestyle="--", linewidth=0.6)
                            fermi_lines.append({
                                "artifact_id": dataset["artifact_id"],
                                "x": position,
                                "unit": "eV",
                                "reference": "source",
                            })

                apply_axis_metadata([ax], axis_metadata)
                style_axes([ax], profile)
                configure_legend([ax], "inside", profile)
                required_output_formats = ("png", "svg")
                outputs = export_figure(
                    fig, output_dir / "cp2k_pdos", profile, mode=export_mode,
                    formats_override=required_output_formats,
                )
                preflight = preflight_figure(
                    fig,
                    [ax],
                    outputs,
                    profile,
                    axis_metadata=axis_metadata,
                    font_info=font_info,
                    export_mode=export_mode,
                    required_formats=required_output_formats,
                )
            finally:
                plt.close(fig)
    except ImportError as exc:
        raise RuntimeError(
            "PDOS plotting requires the existing Data_analysis [plotting] extra (Matplotlib and Pillow)"
        ) from exc

    preflight_path = output_dir / "preflight_report.json"
    write_preflight_report(preflight_path, preflight)
    normalized_descriptor = register_derived_artifact(
        root,
        normalized_path,
        source_artifact_ids=lineage_artifact_ids,
        format_id="json_records",
        source_class="computational_output",
        parser_id="cp2k-pdos-native",
        parser_version=PARSER_VERSION,
        provenance={
            "operation_id": "dft.pdos.plot",
            "operation_version": "1.0.0",
            "energy_reference": energy_axis_reference,
            "projection_selectors": requested,
        },
        parse_status="parsed",
        parse_assurance="structurally_validated",
        quality_status="not_assessed",
        analysis_eligibility="not_assessed",
        use_status="undecided",
        warnings=normalized_dataset["warnings"],
        limitations=normalized_dataset["limitations"],
    )

    figure_descriptors: list[dict[str, Any]] = []
    for extension, record in outputs.items():
        file_path = Path(record["path"])
        figure_descriptors.append(register_derived_artifact(
            root,
            file_path,
            source_artifact_ids=lineage_artifact_ids,
            format_id="png_image" if extension == "png" else "svg_document",
            source_class="manuscript_asset",
            provenance={
                "operation_id": "dft.pdos.plot",
                "operation_version": "1.0.0",
                "figure_id": figure_id,
                "energy_reference": energy_axis_reference,
                "projection_selectors": requested,
                "export_mode": export_mode,
            },
            parse_status="not_attempted",
            parse_assurance="not_applicable",
            quality_status="not_assessed",
            analysis_eligibility="not_assessed",
            use_status="undecided",
            warnings=[item["message"] for item in preflight.get("issues", [])],
            limitations=["Figure preflight checks file/layout integrity, not scientific interpretation."],
        ))

    manifest_path = output_dir / "figure_manifest.json"
    style_path = default_style_path()
    manifest = {
        "schema_version": "1.0.0",
        "figure_id": figure_id,
        "operation_id": "dft.pdos.plot",
        "operation_version": "1.0.0",
        "source_artifacts": [
            {**item, "path": dataset["source_path"]}
            for item, dataset in zip(source_locators, datasets)
        ],
        "required_output_formats": list(required_output_formats),
        "normalized_dataset_artifact": {
            "artifact_id": normalized_descriptor["artifact_id"],
            "sha256": normalized_descriptor["sha256"],
            "path": normalized_descriptor["relative_path"],
        },
        "series": [
            {
                "artifact_id": item["artifact_id"],
                "projection": item["projection"],
                "spin_channel": item["spin_channel"],
                "scope": {
                    "kind_name": item["kind_name"],
                    "kind_index": item["kind_index"],
                    "list_index": item["list_index"],
                },
                "source_column_index": item["source_column_index"],
            }
            for item in plot_series
        ],
        "axes": axis_metadata,
        "plot_plan": {
            "projection_selectors": requested,
            "width_class": width_decision["width_class"],
            "width_selection_reason": width_decision["selection_reason"],
            "spin_channels": sorted(requested_spins) if requested_spins else None,
            "excluded_artifact_ids": excluded_artifact_ids,
            "energy_reference": energy_axis_reference,
            "energy_reference_reason": reference_reason,
            "energy_alignment_decision": alignment_decision,
            "potential_alignment_provenance": potential_alignment_provenance,
            "allow_unaligned_absolute": allow_unaligned_absolute,
            "width_decision": width_decision,
            "legend_mode": "inside",
        },
        "physical_canvas": {
            "width_cm": width_cm,
            "height_cm": height_cm,
            "bbox_inches": None,
            "layout_engine": profile["rendering"]["layout_engine"],
        },
        "style_profile": {
            "profile_id": profile["profile_id"],
            "profile_version": profile["profile_version"],
            "path": str(style_path),
            "sha256": _sha256(style_path),
        },
        "export_mode": export_mode,
        "outputs": {
            extension: {
                "path": record["path"],
                "sha256": _sha256(Path(record["path"])),
                "bytes": Path(record["path"]).stat().st_size,
                "artifact_id": descriptor["artifact_id"],
                "artifact_sha256": descriptor["sha256"],
                "dpi": record.get("dpi"),
            }
            for (extension, record), descriptor in zip(outputs.items(), figure_descriptors)
        },
        "preflight": {
            "status": preflight["status"],
            "report_file": preflight_path.name,
            "summary": preflight["summary"],
            "fermi_lines": fermi_lines,
        },
        "software": {
            "python": sys.version.split()[0],
            "matplotlib": importlib.metadata.version("matplotlib"),
            "data_analysis": _safe_package_version("data-analysis"),
            "cp2k_pdos_parser": PARSER_VERSION,
        },
        "artifact_lifecycle": {
            "operation_journal_path": _journal_path,
            "commit_protocol": "stage outputs, register append-only Artifacts, then persist Analysis Run; preserve all registered files on partial failure",
        },
        "warnings": normalized_dataset["warnings"] + [
            item["message"] for item in preflight.get("issues", [])
            if item.get("status") == "WARN"
        ],
        "limitations": normalized_dataset["limitations"],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    preflight_descriptor = register_derived_artifact(
        root,
        preflight_path,
        source_artifact_ids=lineage_artifact_ids,
        format_id="json_records",
        source_class="computational_output",
        provenance={"operation_id": "dft.pdos.plot", "figure_id": figure_id},
        parse_status="parsed",
        parse_assurance="structurally_validated",
        quality_status="not_assessed",
        analysis_eligibility="not_assessed",
        use_status="undecided",
        warnings=[item["message"] for item in preflight.get("issues", [])],
        limitations=["A passing figure preflight is not scientific QC."],
    )
    manifest_descriptor = register_derived_artifact(
        root,
        manifest_path,
        source_artifact_ids=lineage_artifact_ids,
        format_id="json_records",
        source_class="computational_output",
        provenance={"operation_id": "dft.pdos.plot", "figure_id": figure_id},
        parse_status="parsed",
        parse_assurance="structurally_validated",
        quality_status="not_assessed",
        analysis_eligibility="not_assessed",
        use_status="undecided",
        warnings=manifest["warnings"],
        limitations=manifest["limitations"],
    )

    outputs_for_run = [
        normalized_descriptor,
        *figure_descriptors,
        preflight_descriptor,
        manifest_descriptor,
    ]
    analysis = create_dft_analysis_run_from_project(
        project_root=str(root),
        input_artifact_ids=lineage_artifact_ids,
        output_artifacts=outputs_for_run,
        operation_id="dft.pdos.plot",
        operation_version="1.0.0",
        parameters={
            "artifact_ids": source_ids,
            "calculation_input_artifact_ids": calculation_input_artifact_ids,
            "projection_selectors": requested,
            "spin_channels": sorted(requested_spins) if requested_spins else None,
            "excluded_artifact_ids": excluded_artifact_ids,
            "energy_reference_requested": energy_reference,
            "energy_reference_resolved": energy_axis_reference,
            "energy_alignment_decision": alignment_decision,
            "potential_alignment_provenance": potential_alignment_provenance,
            "allow_unaligned_absolute": allow_unaligned_absolute,
            "calculation_family_evidence": [
                item.get("calculation_family_evidence") for item in datasets
            ],
            "calculation_reference_ids": [
                item.get("calculation_reference_id") for item in datasets
            ],
            "caller_calculation_reference_ids": [
                item.get("caller_calculation_reference_id") for item in datasets
            ],
            "width_class": width_decision["width_class"],
            "export_mode": export_mode,
        },
        software={
            "data-analysis": manifest["software"]["data_analysis"],
            "python": manifest["software"]["python"],
            "matplotlib": manifest["software"]["matplotlib"],
            "cp2k-pdos-native": PARSER_VERSION,
        },
        parser_id="cp2k-pdos-native",
        parser_version=PARSER_VERSION,
        units={"energy": "eV", "projection": projection_unit},
        assumptions=normalized_dataset["assumptions"],
        warnings=manifest["warnings"],
        source_locators=source_locators,
        qc_status="not_assessed" if preflight["status"] != "FAIL" else "blocked",
        status="completed" if preflight["status"] != "FAIL" else "partial",
        environment={"platform": sys.platform, "export_mode": export_mode},
    )

    summary = {
        "figure_id": figure_id,
        "status": preflight["status"],
        "analysis_run_id": analysis["analysis_run"]["analysis_run_id"],
        "analysis_run_path": analysis["record_path"],
        "normalized_dataset_artifact": {
            "artifact_id": normalized_descriptor["artifact_id"],
            "sha256": normalized_descriptor["sha256"],
            "path": normalized_descriptor["relative_path"],
        },
        "figure_artifacts": [
            {
                "artifact_id": item["artifact_id"],
                "sha256": item["sha256"],
                "path": item["relative_path"],
            }
            for item in figure_descriptors
        ],
        "manifest_artifact": {
            "artifact_id": manifest_descriptor["artifact_id"],
            "path": manifest_descriptor["relative_path"],
        },
        "preflight_artifact": {
            "artifact_id": preflight_descriptor["artifact_id"],
            "path": preflight_descriptor["relative_path"],
        },
        "preview_path": next(
            (item["relative_path"] for item in figure_descriptors if item["artifact"]["original_name"].endswith(".png")),
            None,
        ),
        "preflight_summary": preflight["summary"],
        "issues": [
            {"id": item["id"], "status": item["status"], "message": item["message"]}
            for item in preflight.get("issues", [])
        ],
        "warnings": normalized_dataset["warnings"],
        "operation_journal_path": _journal_path,
        "energy_alignment_decision": alignment_decision,
    }
    return {
        "schema_version": "1.0.0",
        "operation_id": "dft.pdos.plot",
        "operation_version": "1.0.0",
        "status": "completed" if preflight["status"] != "FAIL" else "preflight_failed",
        "result": summary,
    }


def _safe_package_version(package: str) -> str:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def run_cp2k_pdos_plot(**parameters: Any) -> dict[str, Any]:
    """Run CP2K PDOS broadening through the pinned chem-scitoolkit API.

    State-resolved PDOS is never rendered as discrete scatter points. The
    toolkit performs Gaussian broadening, and the adapter exports the exact
    post-broadening, Fermi-aligned arrays used for the publication figure.
    """
    from .chem_scitoolkit_operations import run_chem_scitoolkit_operation

    return run_chem_scitoolkit_operation("dft.pdos.plot", **parameters)
