"""CP2K .out SCF reader and registered convergence-plot operation."""
from __future__ import annotations

import importlib.metadata
import json
import math
import re
from pathlib import Path
from typing import Any

PARSER_VERSION = "1.0.1"
_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][+-]?\d+)?"
_NUM_RE = re.compile(rf"^{_NUM}$")
_ENERGY_START = re.compile(r"^\s*ENERGY\|\s*Total\s+FORCE_EVAL\b", re.I)
_ENERGY_UNIT = r"(?:a\.?u\.?|hartree|ha|ev|kcalmol|kjmol|ry)"
_ENERGY = re.compile(
    rf"^\s*ENERGY\|\s*Total\s+FORCE_EVAL\b(?P<label>.*?)"
    rf"(?:\[\s*(?P<bracket_unit>{_ENERGY_UNIT})\s*\]|"
    rf"\(\s*(?P<paren_unit>{_ENERGY_UNIT})\s*\))?"
    rf"(?:\s*:)?\s*(?P<value>{_NUM})(?:\s|$)", re.I
)
_RUN_TYPE = re.compile(r"^\s*GLOBAL\|\s*Run type\s*:?\s*(?P<value>.+?)\s*$", re.I)
_VERSION = re.compile(r"^\s*CP2K\|\s*version string\s*:\s*(?P<value>.+?)\s*$", re.I)
_CONVERGED = re.compile(r"SCF run converged in\s+(\d+)\s+steps?", re.I)
_NOT_CONVERGED = re.compile(r"SCF run NOT converged", re.I)
_WARNING = re.compile(r"^\s*\*{3}\s*WARNING\b", re.I)
_ERROR = re.compile(r"^\s*\*{3}\s*(?:ERROR|ABORT)\b|^\s*PROGRAM STOPPED IN\b", re.I)


def _number(value: str) -> float:
    result = float(value.replace("D", "E").replace("d", "e"))
    if not math.isfinite(result):
        raise ValueError(f"non-finite CP2K numeric value at source token {value!r}")
    return result


def _table_header(line: str) -> bool:
    header = " ".join(line.casefold().split())
    return header.startswith("step ") and "update method" in header and "total energy" in header


def _iteration(line: str, *, has_change: bool) -> dict[str, Any] | None:
    tokens = line.split()
    if len(tokens) < 4 or not tokens[0].isdigit():
        return None
    first_numeric = next(
        (i for i, token in enumerate(tokens[1:], 1) if _NUM_RE.fullmatch(token)), None
    )
    if first_numeric is None or first_numeric == 1:
        return None
    method = " ".join(tokens[1:first_numeric])
    numeric = tokens[first_numeric:]
    if not method or not all(_NUM_RE.fullmatch(token) for token in numeric):
        return None
    values = [_number(token) for token in numeric]
    convergence = energy = change = None
    change_source = None
    if method.casefold().endswith(" ls"):
        # OT line-search rows do not print all of the normal convergence/change columns.
        if len(values) < 2:
            return None
        energy = values[-1]
    elif has_change:
        if len(values) < 4:
            return None
        convergence, energy, change = values[-3:]
        change_source = "cp2k_change_column"
    else:
        if len(values) < 3:
            return None
        convergence, energy = values[-2:]
    return {
        "iteration": int(tokens[0]), "update_method": method,
        "convergence": convergence, "total_energy": energy, "energy_change": change,
        "energy_change_source": change_source, "energy_unit": None,
    }


def parse_cp2k_output(path: str | Path) -> dict[str, Any]:
    """Parse explicit CP2K-labelled fields; preserve separate runs, blocks and line locators."""
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(source)

    runs: list[dict[str, Any]] = [{
        "run_index": 1, "start_line_number": None, "run_type": None,
        "termination_state": "incomplete_or_unknown", "termination_line_number": None,
    }]
    segments: list[dict[str, Any]] = []
    energies: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    run_index = 1
    run_started = False
    run_type: str | None = None
    program_version: str | None = None
    identity_seen = False
    block_index = 0
    current: dict[str, Any] | None = None
    in_table = False
    has_change = True
    previous_step: int | None = None
    series_index = 1

    def close_segment(end_line: int | None) -> None:
        nonlocal current, in_table
        if current is not None:
            current["end_line_number"] = end_line
            current["iteration_count"] = len(current["iterations"])
            if not current["iterations"]:
                current["missing_fields"].append("scf_iteration_table")
            if current["convergence_state"] == "unknown":
                current["missing_fields"].append("scf_convergence_state")
            segments.append(current)
            current = None
        in_table = False

    def start_segment(line_number: int, implicit: bool = False) -> dict[str, Any]:
        nonlocal block_index, previous_step, series_index, in_table
        block_index += 1
        previous_step = None
        series_index = 1
        in_table = False
        return {
            "segment_id": f"run-{run_index:03d}-scf-{block_index:03d}",
            "run_index": run_index, "scf_block_index": block_index,
            "calculation_stage": run_type, "start_line_number": line_number,
            "end_line_number": None, "implicit_start": implicit,
            "convergence_state": "unknown", "reported_converged_steps": None,
            "termination_state": "incomplete_or_unknown",
            "iterations": [], "force_eval_energies": [],
            "energy_unit": None, "energy_unit_status": "unknown",
            "missing_fields": [],
        }

    with source.open("r", encoding="utf-8-sig", errors="replace") as stream:
        for line_number, raw in enumerate(stream, 1):
            line = raw.rstrip("\r\n")
            upper = line.upper()
            if "CP2K|" in upper or "CP2K VERSION" in upper:
                identity_seen = True
            version_match = _VERSION.match(line)
            if version_match:
                program_version = version_match.group("value").strip()

            if "PROGRAM STARTED AT" in upper:
                close_segment(line_number - 1)
                if run_started:
                    run_index += 1
                    run_type = None
                    runs.append({
                        "run_index": run_index, "start_line_number": line_number,
                        "run_type": run_type, "termination_state": "incomplete_or_unknown",
                        "termination_line_number": None,
                    })
                else:
                    run_started = True
                    runs[0]["start_line_number"] = line_number

            type_match = _RUN_TYPE.match(line)
            if type_match:
                run_type = type_match.group("value").strip()
                runs[-1]["run_type"] = run_type

            if "PROGRAM ENDED AT" in upper:
                runs[-1]["termination_state"] = "normal_termination"
                runs[-1]["termination_line_number"] = line_number
            if _ERROR.match(line):
                runs[-1]["termination_state"] = "aborted"
                runs[-1]["termination_line_number"] = line_number
                errors.append({"line_number": line_number, "message": line.strip()})
            if _WARNING.match(line):
                warnings.append({"line_number": line_number, "message": line.strip()})

            if "SCF WAVEFUNCTION OPTIMIZATION" in upper:
                close_segment(line_number - 1)
                current = start_segment(line_number)
                continue

            if current is None and _table_header(line):
                current = start_segment(line_number, implicit=True)
            if current is not None and _table_header(line):
                in_table = True
                has_change = "change" in " ".join(line.casefold().split())
                current["table_header_line_number"] = line_number
                continue

            if _NOT_CONVERGED.search(line):
                if current is None:
                    current = start_segment(line_number, implicit=True)
                current["convergence_state"] = "not_converged"
                in_table = False
                warnings.append({"line_number": line_number, "message": "SCF run NOT converged."})
            else:
                converged = _CONVERGED.search(line)
                if converged:
                    if current is None:
                        current = start_segment(line_number, implicit=True)
                    current["convergence_state"] = "converged"
                    current["reported_converged_steps"] = int(converged.group(1))
                    in_table = False

            if current is not None and in_table:
                row = _iteration(line, has_change=has_change)
                if row is not None:
                    step = row["iteration"]
                    if previous_step is not None and step <= previous_step:
                        series_index += 1
                        previous_step = None
                    previous_step = step
                    row.update({
                        "record_index": len(current["iterations"]) + 1,
                        "series_index": series_index,
                        "source_line_number": line_number,
                        "source_line": line.strip(),
                        "locator": {"line_number": line_number},
                    })
                    current["iterations"].append(row)
                    continue
                if line.strip() and any(mark in upper for mark in (
                    "ENERGY|", "SCF RUN ", "PROGRAM ", "FORCE_EVAL", "GLOBAL|"
                )):
                    in_table = False

            if _ENERGY_START.match(line):
                match = _ENERGY.match(line)
                if not match:
                    raise ValueError(f"malformed Total FORCE_EVAL energy line {line_number}")
                unit_value = match.group("bracket_unit") or match.group("paren_unit")
                unit = unit_value.strip() if unit_value else None
                record = {
                    "energy_definition": "Total FORCE_EVAL energy",
                    "force_eval_label": match.group("label").strip(),
                    "value": _number(match.group("value")),
                    "unit": unit or None,
                    "source_line_number": line_number,
                    "source_line": line.strip(),
                    "locator": {"line_number": line_number},
                    "run_index": run_index,
                    "scf_segment_id": current["segment_id"] if current else None,
                }
                energies.append(record)
                if current is not None:
                    current["force_eval_energies"].append(record)

    close_segment(None)
    if not identity_seen:
        raise ValueError("CP2K output identity marker is missing")

    for segment in segments:
        # CP2K's SCF iteration table reports internal atomic-unit energies.
        # ENERGY_UNIT controls the separate Total FORCE_EVAL summary line; do
        # not copy that possibly customized unit onto the SCF iteration values.
        if segment["iterations"]:
            segment["energy_unit"] = "a.u."
            segment["energy_unit_status"] = "cp2k_scf_table_atomic_units"
        for item in segment["iterations"]:
            # energy_change is the CP2K source Change column only. Missing source
            # cells (notably OT LS rows) remain null; derived deltas need a
            # separate schema field and are deliberately not synthesized here.
            item["energy_unit"] = segment["energy_unit"]
        run = next((item for item in runs if item["run_index"] == segment["run_index"]), None)
        if run:
            segment["termination_state"] = run["termination_state"]
        if not segment["force_eval_energies"]:
            segment["missing_fields"].append("total_force_eval_energy_summary")
        if not segment["iterations"]:
            segment["missing_fields"].append("iteration_total_energy")

    missing = []
    if not segments:
        missing.append("scf_segments")
    if not energies:
        missing.append("total_force_eval_energy")
    if not any(item["iterations"] for item in segments):
        missing.append("scf_iteration_energies")
    if not any(item["convergence_state"] != "unknown" for item in segments):
        missing.append("scf_convergence_state")
    if not any(item["termination_state"] != "incomplete_or_unknown" for item in runs):
        missing.append("program_termination_state")

    return {
        "parser_id": "stdlib-cp2k-out", "parser_version": PARSER_VERSION,
        "program_version": program_version, "run_contexts": runs,
        "scf_segments": segments, "force_eval_energies": energies,
        "termination_state": runs[-1]["termination_state"],
        "warnings": warnings, "errors": errors, "missing_fields": missing,
        "limitations": [
            "SCF iteration energies are sourced only from the labelled SCF table.",
            "ENERGY| Total FORCE_EVAL is a separate summary record, never an SCF iteration.",
            "SCF table energies use CP2K atomic units; ENERGY_UNIT on the separate Total FORCE_EVAL summary is preserved independently.",
            "SCF blocks and appended restart runs remain separate; iteration resets create separate series.",
            "No scientific QC or convergence-threshold judgment is performed.",
        ],
    }


def _sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _discard_unjournaled_staging_directory(target: Path) -> bool:
    """Remove only a provably unpublished initial staging directory.

    Before the first journal is committed no Artifact can reference this
    directory. Cleanup is deliberately limited to an empty directory or the
    single regular temporary file used by _write_operation_journal; unknown
    files, symlinks, and an already-published journal are never removed.
    """
    if target.is_symlink() or not target.is_dir():
        return False

    temporary = target / "operation_journal.json.tmp"
    try:
        entries = list(target.iterdir())
        if entries:
            if (
                len(entries) != 1
                or entries[0] != temporary
                or temporary.is_symlink()
                or not temporary.is_file()
            ):
                return False
            temporary.unlink()
        target.rmdir()
    except OSError:
        return False
    return True


def _write_operation_journal(path: Path, journal: dict[str, Any]) -> None:
    """Atomically checkpoint an SCF plot operation without rewriting registry history."""
    temporary = path.with_name(path.name + ".tmp")
    if temporary.is_symlink():
        raise ValueError(f"refusing symlink operation-journal temporary file: {temporary}")
    temporary.write_text(
        json.dumps(journal, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _find_registered_output(
    root: Path,
    output_path: Path,
    *,
    expected_sha256: str,
    source_artifact_id: str,
    expected_format: str,
) -> dict[str, Any] | None:
    """Find and byte-verify a prior registration at this deterministic output path."""
    from .artifact_store import resolve_artifact_path

    relative = output_path.resolve(strict=True).relative_to(root.resolve(strict=True)).as_posix()
    artifact_dir = root / "registry" / "artifacts"
    if not artifact_dir.is_dir():
        return None

    matches: list[dict[str, Any]] = []
    for record_path in artifact_dir.glob("*.json"):
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict):
            continue
        locator = record.get("stored_relative_path") or record.get("relative_path")
        if locator != relative:
            continue
        artifact_id = record.get("artifact_id")
        provenance = record.get("provenance") if isinstance(record.get("provenance"), dict) else {}
        if (
            not isinstance(artifact_id, str)
            or record.get("format_id") != expected_format
            or str(record.get("sha256") or "").lower() != expected_sha256.lower()
            or list(record.get("parent_artifact_ids") or []) != [source_artifact_id]
            or provenance.get("operation_id") != "dft.scf.convergence.plot"
            or provenance.get("operation_version") != "1.0.0"
        ):
            raise RuntimeError(
                f"registered Artifact at {relative} conflicts with the current SCF operation"
            )
        registered_path = resolve_artifact_path(root, artifact_id)
        if (
            registered_path.resolve(strict=True) != output_path.resolve(strict=True)
            or _sha256_file(registered_path).lower() != expected_sha256.lower()
        ):
            raise RuntimeError(
                f"registered Artifact {artifact_id} does not resolve to the staged bytes at {relative}"
            )
        matches.append({
            "artifact_id": artifact_id,
            "sha256": expected_sha256.lower(),
            "role": "derived_output",
            "format_id": expected_format,
            "source_locator": {
                "stored_relative_path": relative,
                "original_name": record.get("original_name"),
            },
            "relative_path": relative,
            "stored_relative_path": relative,
            "record_path": str(record_path),
            "artifact": record,
        })

    if len(matches) > 1:
        raise RuntimeError(f"multiple registry records point to the same SCF output: {relative}")
    return matches[0] if matches else None


def plot_scf_convergence(
    *, project_root: str | Path, source_artifact_id: str, dpi: int = 180
) -> dict[str, Any]:
    """Plot verified CP2K SCF data with a recoverable output/Artifact commit journal."""
    from .artifact_store import (
        _reject_symlink_components, load_artifact_record,
        register_derived_artifact, resolve_artifact_path,
    )
    from .dft_provenance import create_dft_analysis_run, persist_dft_analysis_run
    from .dft_readers import read_dft_file

    root = Path(project_root).expanduser().resolve(strict=True)
    if not 72 <= dpi <= 600:
        raise ValueError("dpi must be in [72, 600]")
    source = load_artifact_record(root, source_artifact_id)
    if source.get("format_id") != "cp2k_output":
        return {"status": "unsupported_format", "error": "source Artifact must be registered as cp2k_output"}
    parsed = read_dft_file(
        resolve_artifact_path(root, source_artifact_id),
        format_id="cp2k_output", reader_id="stdlib-cp2k-out",
    )
    if parsed.get("status") != "parsed":
        return {
            "status": "parse_failed", "reader_result": parsed,
            "error": parsed.get("error"), "source_artifact_id": source_artifact_id,
        }

    # Admit only series that will actually draw at least two energy points.
    # A segment-wide count is insufficient when an iteration reset splits it
    # into multiple singleton series.
    groups: dict[str, list[tuple[dict[str, Any], dict[int, list[dict[str, Any]]]]]] = {}
    skipped: list[str] = []
    for segment in parsed["data"]["scf_segments"]:
        unit = segment.get("energy_unit")
        rows_by_series: dict[int, list[dict[str, Any]]] = {}
        if isinstance(unit, str) and unit:
            for item in segment["iterations"]:
                if item.get("total_energy") is None or not item.get("energy_unit"):
                    continue
                rows_by_series.setdefault(int(item["series_index"]), []).append(item)
        drawable = {
            series_id: rows
            for series_id, rows in rows_by_series.items()
            if len(rows) >= 2
        }
        if drawable:
            groups.setdefault(unit, []).append((segment, drawable))
        else:
            skipped.append(segment["segment_id"])

    if not groups:
        return {
            "status": "insufficient_data", "source_artifact_id": source_artifact_id,
            "source_sha256": source["sha256"], "skipped_segments": skipped,
            "missing_fields": parsed["data"]["missing_fields"],
            "warnings": [
                "No individual SCF series has at least two iteration energies and an explicit energy unit; no plot or derived Artifact was created."
            ],
        }

    try:
        import matplotlib
        matplotlib.use("Agg", force=True)
        import matplotlib.pyplot as plt
        matplotlib_version = importlib.metadata.version("matplotlib")
    except (ImportError, importlib.metadata.PackageNotFoundError) as exc:
        return {"status": "operation_unavailable", "error": f"Install .[plotting]: {exc}"}

    source_sha = str(source["sha256"]).lower()
    target = root / "data" / "derived" / "cp2k_scf_convergence" / f"{source_artifact_id}_{source_sha[:12]}"
    operations_dir = target.parent / ".operations"
    journal_path = operations_dir / f"{target.name}.json"
    if target.is_symlink():
        return {"status": "output_conflict", "error": f"refusing symlink output directory {target}"}

    try:
        _reject_symlink_components(root, operations_dir)
        operations_dir.mkdir(parents=True, exist_ok=True)
        _reject_symlink_components(root, operations_dir)
    except (OSError, ValueError) as exc:
        return {
            "status": "output_conflict",
            "error": f"SCF operations journal path is not safe: {type(exc).__name__}: {exc}",
        }

    def new_initial_journal() -> dict[str, Any]:
        return {
            "schema_version": "1.0.0",
            "operation_id": "dft.scf.convergence.plot",
            "operation_version": "1.0.0",
            "source_artifact_id": source_artifact_id,
            "source_sha256": source_sha,
            "dpi": dpi,
            "stage": "staging",
            "status": "in_progress",
            "output_files": [],
            "registered_artifacts": [],
            "analysis_run_id": None,
            "analysis_run_path": None,
            "last_error": None,
        }

    expected_identity = {
        "schema_version": "1.0.0",
        "operation_id": "dft.scf.convergence.plot",
        "operation_version": "1.0.0",
        "source_artifact_id": source_artifact_id,
        "source_sha256": source_sha,
        "dpi": dpi,
    }
    journal: dict[str, Any] | None = None
    legacy_diagnostic_needs_persist = False
    legacy_journal_needs_migration = False

    if journal_path.is_symlink():
        return {
            "status": "output_conflict",
            "error": f"refusing symlink SCF operations journal: {journal_path}",
        }

    if journal_path.is_file():
        try:
            journal = json.loads(journal_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return {"status": "output_conflict", "error": f"invalid SCF recovery journal: {exc}"}
    elif journal_path.exists():
        return {
            "status": "output_conflict",
            "error": f"SCF operations journal path is not a regular file: {journal_path}",
        }
    elif target.exists():
        # Migrate a journal created by the previous in-target layout. An
        # unjournaled legacy directory is removed only when it is provably
        # unpublished and contains no unknown entries.
        legacy_journal_path = target / "operation_journal.json"
        if legacy_journal_path.is_file() and not legacy_journal_path.is_symlink():
            try:
                journal = json.loads(legacy_journal_path.read_text(encoding="utf-8"))
                legacy_journal_needs_migration = True
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                journal = new_initial_journal()
                journal.update({
                    "stage": "legacy_unjournaled_staging",
                    "status": "recovery_required",
                    "last_error": {
                        "type": type(exc).__name__,
                        "message": f"legacy in-target journal is unreadable: {exc}",
                    },
                })
                legacy_diagnostic_needs_persist = True
        elif not _discard_unjournaled_staging_directory(target):
            try:
                entries = sorted(item.name for item in target.iterdir())
            except OSError as exc:
                entries = [f"<directory listing failed: {type(exc).__name__}: {exc}>"]
            journal = new_initial_journal()
            journal.update({
                "stage": "legacy_unjournaled_staging",
                "status": "recovery_required",
                "last_error": {
                    "type": "UnjournaledStagingDirectory",
                    "message": (
                        "Legacy output directory contains unknown entries; "
                        "contents were preserved for inspection."
                    ),
                    "entries": entries,
                },
            })
            legacy_diagnostic_needs_persist = True
        # A safe empty/temporary-only legacy staging directory was removed;
        # a fresh parent-level journal is initialized below.

    if journal is not None and legacy_journal_needs_migration:
        if not isinstance(journal, dict):
            return {"status": "output_conflict", "error": "legacy SCF journal must contain a JSON object"}
        if any(journal.get(key) != value for key, value in expected_identity.items()):
            return {"status": "output_conflict", "error": "legacy SCF journal belongs to a different operation identity"}

    if legacy_diagnostic_needs_persist:
        try:
            _write_operation_journal(journal_path, journal)
        except Exception as exc:
            return {
                "status": "artifact_recovery_required",
                "error": (
                    "could not persist legacy SCF recovery diagnostic: "
                    f"{type(exc).__name__}: {exc}"
                ),
                "recovery_journal_path": journal_path.relative_to(root).as_posix(),
                "retryable": not journal_path.with_name(
                    journal_path.name + ".tmp"
                ).is_symlink(),
            }
        return {
            "status": "artifact_recovery_required",
            "error": (
                "legacy SCF output directory is preserved because it is not a safe "
                "empty staging directory; inspect the parent-level recovery journal "
                "before retrying"
            ),
            "recovery_journal_path": journal_path.relative_to(root).as_posix(),
            "retryable": False,
        }

    if legacy_journal_needs_migration:
        try:
            _write_operation_journal(journal_path, journal)
        except Exception as exc:
            return {
                "status": "artifact_recovery_required",
                "error": (
                    "could not migrate the legacy SCF recovery journal: "
                    f"{type(exc).__name__}: {exc}"
                ),
                "recovery_journal_path": journal_path.relative_to(root).as_posix(),
                "retryable": not journal_path.with_name(journal_path.name + ".tmp").is_symlink(),
            }

    if journal is not None:
        if not isinstance(journal, dict):
            return {
                "status": "output_conflict",
                "error": "SCF recovery journal must contain a JSON object",
            }
        if any(journal.get(key) != value for key, value in expected_identity.items()):
            return {
                "status": "output_conflict",
                "error": "existing SCF recovery journal belongs to a different operation identity",
            }

        if journal.get("stage") == "legacy_unjournaled_staging":
            if target.exists() and not _discard_unjournaled_staging_directory(target):
                return {
                    "status": "artifact_recovery_required",
                    "error": (
                        "legacy SCF output directory is preserved because it is not a safe "
                        "empty staging directory; inspect the parent-level recovery journal "
                        "before retrying"
                    ),
                    "recovery_journal_path": journal_path.relative_to(root).as_posix(),
                    "retryable": False,
                }
            journal = new_initial_journal()
            try:
                _write_operation_journal(journal_path, journal)
            except Exception as exc:
                return {
                    "status": "artifact_recovery_required",
                    "error": (
                        "could not checkpoint SCF recovery after legacy staging cleanup: "
                        f"{type(exc).__name__}: {exc}"
                    ),
                    "recovery_journal_path": journal_path.relative_to(root).as_posix(),
                    "retryable": not journal_path.with_name(
                        journal_path.name + ".tmp"
                    ).is_symlink(),
                }
    else:
        journal = new_initial_journal()
        # Commit the operation identity outside the output directory first.
        # A temp-write or replace failure therefore cannot leave an unjournaled
        # output directory that blocks the next invocation.
        try:
            _write_operation_journal(journal_path, journal)
        except Exception as exc:
            journal_temporary = journal_path.with_name(journal_path.name + ".tmp")
            return {
                "status": "artifact_recovery_required",
                "error": f"could not initialize SCF operation journal: {type(exc).__name__}: {exc}",
                "recovery_journal_path": journal_path.relative_to(root).as_posix(),
                "output_directory_created": False,
                "retryable": not journal_temporary.is_symlink(),
            }

    if journal.get("status") == "completed":
        return {"status": "output_conflict", "error": f"SCF operation already completed at {target}"}
    if journal.get("status") not in {"in_progress", "recovery_required"}:
        return {"status": "output_conflict", "error": f"SCF recovery journal has unsupported state {journal.get('status')!r}"}

    # The parent-level journal is durable before the output directory is made.
    # If the directory creation itself fails, the next call resumes from it.
    if not target.exists():
        target.mkdir(parents=True, exist_ok=False)


    plots: list[dict[str, Any]] = []
    output_files: list[dict[str, str]] = []
    records_path = target / "scf_records.json"
    try:
        if journal.get("stage") not in {"outputs_staged", "artifacts_registered", "analysis_run_persisted"}:
            # No Artifact is registered until the complete output set is staged.
            # Rewriting partial files here is safe because this stage has not
            # published any registry references.
            for unit, segment_entries in sorted(groups.items()):
                slug = re.sub(r"[^a-z0-9]+", "_", unit.casefold()).strip("_") or "unit"
                image_path = target / f"scf_convergence_{slug}.png"
                fig, (energy_ax, change_ax) = plt.subplots(
                    2, 1, figsize=(8.4, 7.2), constrained_layout=True
                )
                plotted = []
                try:
                    for segment, drawable in segment_entries:
                        series_ids = sorted(drawable)
                        for series_id in series_ids:
                            rows = drawable[series_id]
                            x = [int(item["iteration"]) for item in rows]
                            y = [float(item["total_energy"]) for item in rows]
                            label = segment["segment_id"] + (
                                f" / series {series_id}" if len(series_ids) > 1 else ""
                            )
                            energy_ax.plot(x, y, marker="o", label=label)
                            deltas = [
                                item for item in rows
                                if item.get("energy_change") is not None
                            ]
                            if deltas:
                                change_ax.plot(
                                    [int(item["iteration"]) for item in deltas],
                                    [float(item["energy_change"]) for item in deltas],
                                    marker="o", label=label,
                                )
                            plotted.append({
                                "segment_id": segment["segment_id"],
                                "series_index": series_id,
                                "source_line_numbers": [
                                    int(item["source_line_number"]) for item in rows
                                ],
                            })
                    energy_ax.set(
                        title="CP2K SCF total energy", xlabel="SCF iteration",
                        ylabel=f"SCF table total energy [{unit}]",
                    )
                    energy_ax.grid(True, alpha=0.3)
                    energy_ax.legend(loc="best", fontsize="small")
                    change_ax.set(
                        title="SCF energy change", xlabel="SCF iteration",
                        ylabel=f"CP2K Change column [{unit}]",
                    )
                    change_ax.grid(True, alpha=0.3)
                    if change_ax.lines:
                        change_ax.legend(loc="best", fontsize="small")
                    else:
                        change_ax.text(
                            0.5, 0.5, "No source Change-column values available",
                            ha="center", va="center", transform=change_ax.transAxes,
                        )
                    fig.savefig(image_path, dpi=dpi, format="png")
                finally:
                    plt.close(fig)
                plots.append({
                    "path": image_path,
                    "relative_path": image_path.relative_to(root).as_posix(),
                    "energy_unit": unit,
                    "segments": plotted,
                })

            payload = {
                "schema_version": "1.0.0",
                "operation_id": "dft.scf.convergence.plot",
                "operation_version": "1.0.0",
                "source_artifact_id": source_artifact_id,
                "source_sha256": source_sha,
                "source_locator": {
                    "relative_path": source.get("stored_relative_path") or source.get("relative_path"),
                    "original_name": source.get("original_name"),
                },
                "parser": {
                    "parser_id": parsed["reader_id"],
                    "parser_version": parsed["reader_version"],
                },
                "parameters": {"dpi": dpi},
                "scf_segments": parsed["data"]["scf_segments"],
                "force_eval_energies": parsed["data"]["force_eval_energies"],
                "missing_fields": parsed["data"]["missing_fields"],
                "warnings": parsed["warnings"],
                "limitations": parsed["data"]["limitations"],
                "plots": [
                    {key: value for key, value in item.items() if key != "path"}
                    for item in plots
                ],
            }
            records_path.write_text(
                json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
                encoding="utf-8",
            )
            output_paths = [(records_path, "json_records")] + [
                (item["path"], "png_image") for item in plots
            ]
            output_files = [
                {
                    "relative_path": path.relative_to(root).as_posix(),
                    "format_id": format_id,
                    "sha256": _sha256_file(path),
                }
                for path, format_id in output_paths
            ]
            journal.update({
                "stage": "outputs_staged",
                "status": "in_progress",
                "output_files": output_files,
                "last_error": None,
            })
            _write_operation_journal(journal_path, journal)
        else:
            # A retry after publication must use the exact staged bytes. Never
            # silently regenerate bytes under already-published Artifact IDs.
            output_files = list(journal.get("output_files") or [])
            expected_paths = {
                records_path.relative_to(root).as_posix(): "json_records",
            }
            for unit in groups:
                slug = re.sub(r"[^a-z0-9]+", "_", unit.casefold()).strip("_") or "unit"
                image_path = target / f"scf_convergence_{slug}.png"
                expected_paths[image_path.relative_to(root).as_posix()] = "png_image"
            if (
                len(output_files) != len(expected_paths)
                or {item.get("relative_path"): item.get("format_id") for item in output_files} != expected_paths
            ):
                return {"status": "output_conflict", "error": "SCF recovery journal output manifest does not match the current operation"}
            for item in output_files:
                path = root / str(item["relative_path"])
                if (
                    not path.is_file()
                    or path.is_symlink()
                    or _sha256_file(path).lower() != str(item.get("sha256") or "").lower()
                ):
                    return {
                        "status": "output_conflict",
                        "error": f"staged SCF output is missing or has changed: {item.get('relative_path')}",
                    }
            # Reconstruct plot descriptors from the parser's same-SHA source.
            for unit, segment_entries in sorted(groups.items()):
                slug = re.sub(r"[^a-z0-9]+", "_", unit.casefold()).strip("_") or "unit"
                image_path = target / f"scf_convergence_{slug}.png"
                plotted = []
                for segment, drawable in segment_entries:
                    for series_id, rows in sorted(drawable.items()):
                        plotted.append({
                            "segment_id": segment["segment_id"],
                            "series_index": series_id,
                            "source_line_numbers": [
                                int(item["source_line_number"]) for item in rows
                            ],
                        })
                plots.append({
                    "path": image_path,
                    "relative_path": image_path.relative_to(root).as_posix(),
                    "energy_unit": unit,
                    "segments": plotted,
                })

        provenance = {
            "operation_id": "dft.scf.convergence.plot",
            "operation_version": "1.0.0",
            "source_artifact_id": source_artifact_id,
            "source_sha256": source_sha,
            "parser_id": parsed["reader_id"],
            "parser_version": parsed["reader_version"],
            "source_locators": [
                {
                    "segment_id": segment["segment_id"],
                    "iteration_line_numbers": [
                        item["source_line_number"] for item in segment["iterations"]
                    ],
                    "energy_line_numbers": [
                        item["source_line_number"] for item in segment["force_eval_energies"]
                    ],
                }
                for segment in parsed["data"]["scf_segments"]
            ],
            "parameters": {"dpi": dpi},
        }

        derived: list[dict[str, Any]] = []
        specs = [(records_path, "json_records")]
        specs.extend((item["path"], "png_image") for item in plots)
        output_by_path = {item["relative_path"]: item for item in output_files}
        for output_path, format_id in specs:
            relative = output_path.relative_to(root).as_posix()
            output_spec = output_by_path[relative]
            registered = _find_registered_output(
                root, output_path,
                expected_sha256=output_spec["sha256"],
                source_artifact_id=source_artifact_id,
                expected_format=format_id,
            )
            if registered is None:
                if format_id == "json_records":
                    registered = register_derived_artifact(
                        root, output_path, source_artifact_ids=[source_artifact_id],
                        format_id="json_records",
                        parser_id="stdlib-cp2k-out", parser_version=PARSER_VERSION,
                        parse_status="parsed", parse_assurance="structurally_validated",
                        quality_status="not_assessed", analysis_eligibility="not_assessed",
                        use_status="undecided",
                        provenance=provenance, warnings=parsed["warnings"],
                        limitations=parsed["data"]["limitations"],
                    )
                else:
                    plot = next(item for item in plots if item["path"] == output_path)
                    registered = register_derived_artifact(
                        root, output_path, source_artifact_ids=[source_artifact_id],
                        format_id="png_image",
                        parser_id="data_analysis.cp2k_scf_convergence", parser_version="1.0.0",
                        parse_status="not_attempted", parse_assurance="not_applicable",
                        quality_status="not_assessed", analysis_eligibility="not_assessed",
                        use_status="undecided",
                        provenance={**provenance, "energy_unit": plot["energy_unit"]},
                        warnings=parsed["warnings"],
                        limitations=["Diagnostic plot; scientific QC is not assessed."],
                    )
            derived.append(registered)
            journal["registered_artifacts"] = [item["artifact_id"] for item in derived]
            journal["status"] = "in_progress"
            journal["last_error"] = None
            _write_operation_journal(journal_path, journal)

        journal["status"] = "artifacts_registered"
        _write_operation_journal(journal_path, journal)

        run = create_dft_analysis_run(
            operation_id="dft.scf.convergence.plot",
            operation_version="1.0.0",
            input_artifacts=[{
                "artifact_id": source_artifact_id,
                "sha256": source_sha,
                "role": source.get("role") or "input",
                "format_id": source.get("format_id"),
                "source_locator": {
                    "relative_path": source.get("stored_relative_path") or source.get("relative_path"),
                    "original_name": source.get("original_name"),
                },
            }],
            output_artifacts=[{
                key: item[key]
                for key in ("artifact_id", "sha256", "role", "format_id", "source_locator")
            } for item in derived],
            parameters={"dpi": dpi, "source_artifact_id": source_artifact_id},
            software={
                "Data_analysis": "0.3.0",
                "CP2K_output_parser": PARSER_VERSION,
                "matplotlib": matplotlib_version,
            },
            parser_id="stdlib-cp2k-out",
            parser_version=PARSER_VERSION,
            units={"total_energy": ", ".join(sorted(groups))},
            warnings=parsed["warnings"],
            qc_status="not_assessed",
            source_locators=provenance["source_locators"],
        )
        # Analysis Run IDs are deterministic for this input/output identity;
        # persist_dft_analysis_run reuses an identical prior record on retry.
        run_path = persist_dft_analysis_run(str(root), run)
        journal.update({
            "status": "analysis_run_persisted",
            "analysis_run_id": run["analysis_run_id"],
            "analysis_run_path": Path(run_path).resolve().relative_to(root).as_posix(),
            "last_error": None,
        })
        _write_operation_journal(journal_path, journal)

        journal["status"] = "completed"
        _write_operation_journal(journal_path, journal)
        return {
            "status": "completed",
            "operation_id": "dft.scf.convergence.plot",
            "operation_version": "1.0.0",
            "source_artifact_id": source_artifact_id,
            "source_sha256": source_sha,
            "scf_segment_count": len(parsed["data"]["scf_segments"]),
            "skipped_segments": skipped,
            "derived_artifacts": derived,
            "analysis_run_path": str(run_path),
            "warnings": parsed["warnings"],
            "quality_status": "not_assessed",
            "limitations": parsed["data"]["limitations"],
        }
    except Exception as exc:
        # Rollback never deletes output files or registry history. Any Artifact
        # already registered therefore continues to resolve; a later invocation
        # reuses its path/SHA identity and resumes the Analysis Run commit.
        journal.update({
            "status": "recovery_required",
            "last_error": {"type": type(exc).__name__, "message": str(exc)},
        })
        try:
            _write_operation_journal(journal_path, journal)
        except Exception as journal_exc:
            return {
                "status": "artifact_recovery_required",
                "error": f"{type(exc).__name__}: {exc}; additionally could not checkpoint recovery journal: {journal_exc}",
                "recovery_journal_path": journal_path.relative_to(root).as_posix(),
            }
        return {
            "status": "artifact_recovery_required",
            "error": f"{type(exc).__name__}: {exc}",
            "recovery_journal_path": journal_path.relative_to(root).as_posix(),
            "registered_artifact_ids": list(journal.get("registered_artifacts") or []),
        }
