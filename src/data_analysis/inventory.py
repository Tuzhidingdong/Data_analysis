"""Deterministic inventory and conservative identification of research files."""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import posixpath
import re
import shlex
from collections import defaultdict
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

SCHEMA_VERSION = "1.0.0"
DEFAULT_IGNORED_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache"}
SIGNATURES = (
    (b"%PDF-", "pdf_document"),
    (b"\x89HDF\r\n\x1a\n", "hdf5"),
    (b"RAW1.01", "bruker_xrd_raw"),
    (b"RAW4.00", "bruker_xrd_raw"),
    (b"II*\x00", "tiff_image"),
    (b"MM\x00*", "tiff_image"),
    (b"\x89PNG\r\n\x1a\n", "png_image"),
)

def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Hash a file with bounded memory."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()

def _load_registry(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("formats"), list):
        raise ValueError(f"invalid format registry: {path}")
    return payload

def _looks_like_cube(text: str) -> bool:
    """Conservatively recognize the fixed header layout of a Gaussian cube file."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 6:
        return False
    try:
        atom_fields = lines[2].split()
        atom_count = int(atom_fields[0])
        if len(atom_fields) < 4:
            return False
        for line in lines[3:6]:
            fields = line.split()
            if len(fields) < 4:
                return False
            int(fields[0])
            float(fields[1]); float(fields[2]); float(fields[3])
        if abs(atom_count) > 100000:
            return False
        return True
    except (ValueError, IndexError):
        return False


def _looks_like_cp2k_input(text: str) -> bool:
    upper = text.upper()
    return bool(re.search(r"(?m)^\s*&GLOBAL\b", upper) and
                re.search(r"(?m)^\s*&FORCE_EVAL\b", upper))




def _has_symlink_component(path: Path, root: Path) -> bool:
    """Return True when the path or any component below root is a symlink."""
    try:
        relative = path.absolute().relative_to(root.absolute())
    except ValueError:
        return True
    current = root
    if current.is_symlink():
        return True
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def registered_batch_files(
    project_root: str | Path,
    batch_id: str,
) -> tuple[Path, dict[str, dict[str, str]]]:
    """Return only same-batch files whose registered paths and SHA-256 still verify."""
    root = Path(project_root).expanduser().resolve(strict=True)
    if not isinstance(batch_id, str) or not batch_id or "/" in batch_id or "\\" in batch_id:
        raise ValueError("invalid registered batch identifier")
    batch_root = root / "data" / "original_received" / batch_id
    if _has_symlink_component(batch_root, root) or not batch_root.is_dir():
        raise ValueError("registered batch directory is missing or unsafe")
    resolved_batch_root = batch_root.resolve(strict=True)
    try:
        resolved_batch_root.relative_to(root)
    except ValueError as exc:
        raise ValueError("registered batch directory escapes the project root") from exc
    registry_dir = root / "registry" / "artifacts"
    files: dict[str, dict[str, str]] = {}
    if not registry_dir.is_dir() or registry_dir.is_symlink():
        return resolved_batch_root, files

    for record_path in sorted(registry_dir.glob("*.json")):
        if record_path.is_symlink():
            continue
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if record.get("batch_id") != batch_id:
            continue
        relative = record.get("received_relative_path")
        stored = record.get("stored_relative_path") or record.get("relative_path")
        artifact_id = record.get("artifact_id")
        expected_sha = str(record.get("sha256") or "").lower()
        if not all(isinstance(item, str) and item for item in (relative, stored, artifact_id, expected_sha)):
            continue
        relative_posix = PurePosixPath(relative.replace("\\", "/"))
        stored_posix = PurePosixPath(stored.replace("\\", "/"))
        if relative_posix.is_absolute() or ".." in relative_posix.parts:
            continue
        if stored_posix.is_absolute() or ".." in stored_posix.parts:
            continue
        candidate = root.joinpath(*stored_posix.parts)
        if _has_symlink_component(candidate, root):
            continue
        try:
            resolved = candidate.resolve(strict=True)
            resolved_relative = resolved.relative_to(resolved_batch_root).as_posix()
        except (OSError, ValueError):
            continue
        if resolved_relative != relative_posix.as_posix() or not resolved.is_file():
            continue
        try:
            actual_sha = sha256_file(resolved).lower()
        except OSError:
            continue
        if actual_sha != expected_sha:
            continue
        files[relative_posix.as_posix()] = {
            "path": str(resolved),
            "sha256": expected_sha,
            "artifact_id": artifact_id,
        }
    return resolved_batch_root, files


def _cp2k_expanded_lines(
    path: Path,
    *,
    batch_root: Path | None,
    batch_files: dict[str, dict[str, str]] | None,
    max_bytes: int,
) -> tuple[list[tuple[str, int, str]], list[dict[str, str]], dict[str, str], str | None]:
    """Read CP2K text and expand only verified, same-batch @SET/@INCLUDE inputs."""
    variables: dict[str, str] = {}
    included: dict[str, dict[str, str]] = {}
    expanded_lines: list[tuple[str, int, str]] = []
    total_bytes = 0
    active: set[str] = set()
    root_resolved = batch_root.resolve(strict=True) if batch_root is not None else None
    verified_files = batch_files or {}

    def expand_variables(value: str) -> str | None:
        result = value
        for _ in range(16):
            unresolved = False

            def replace_variable(match: re.Match[str]) -> str:
                nonlocal unresolved
                variable = variables.get(match.group(1).casefold())
                if variable is None:
                    unresolved = True
                    return match.group(0)
                return variable

            updated = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", replace_variable, result)
            if unresolved:
                return None
            if updated == result:
                return result
            result = updated
        return None

    def verified_path(relative: str) -> tuple[Path | None, dict[str, str] | None, str | None]:
        if root_resolved is None:
            return None, None, "cp2k_input_contains_unresolved_include"
        normalized = PurePosixPath(relative.replace("\\", "/"))
        if normalized.is_absolute() or not normalized.parts or re.match(r"^[A-Za-z]:", relative):
            return None, None, "cp2k_input_include_path_untrusted"
        candidate = root_resolved.joinpath(*normalized.parts)
        if _has_symlink_component(candidate, root_resolved):
            return None, None, "cp2k_input_include_symlink_refused"
        try:
            resolved = candidate.resolve(strict=True)
            key = resolved.relative_to(root_resolved).as_posix()
        except (OSError, ValueError):
            return None, None, "cp2k_input_include_path_untrusted"
        entry = verified_files.get(key)
        if not isinstance(entry, dict):
            return None, None, "cp2k_input_contains_unresolved_include"
        expected = str(entry.get("sha256") or "").lower()
        artifact_id = str(entry.get("artifact_id") or "")
        if not expected or not artifact_id or not resolved.is_file():
            return None, None, "cp2k_input_include_not_registered_in_batch"
        return resolved, {"relative_path": key, "artifact_id": artifact_id, "sha256": expected}, None

    def visit(file_path: Path, relative: str, root_file: bool, depth: int) -> str | None:
        nonlocal total_bytes
        if depth > 16:
            return "cp2k_input_include_depth_exceeded"
        if relative in active:
            return "cp2k_input_include_cycle"
        entry: dict[str, str] | None = None
        if root_resolved is not None:
            file_path, entry, error = verified_path(relative)
            if error:
                return error
        elif not root_file:
            return "cp2k_input_contains_unresolved_include"

        try:
            before = file_path.stat()
            if before.st_size > max_bytes:
                return "cp2k_input_exceeds_evidence_byte_limit"
            with file_path.open("rb") as stream:
                payload = stream.read(max_bytes + 1)
            after = file_path.stat()
        except OSError as exc:
            return f"cp2k_input_unreadable:{type(exc).__name__}"
        if len(payload) > max_bytes or total_bytes + len(payload) > max_bytes * 4:
            return "cp2k_input_exceeds_evidence_byte_limit"
        if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
            return "cp2k_input_changed_during_evidence_read"
        actual_sha = hashlib.sha256(payload).hexdigest()
        if entry and actual_sha.lower() != entry["sha256"].lower():
            return "cp2k_input_registered_batch_sha256_mismatch"
        total_bytes += len(payload)
        try:
            text = payload.decode("utf-8-sig")
        except UnicodeDecodeError:
            return "cp2k_input_unreadable:UnicodeDecodeError"

        if entry and not root_file:
            included[entry["artifact_id"]] = entry
        active.add(relative)
        try:
            for number, raw in enumerate(text.splitlines(), start=1):
                clean = raw.split("!", 1)[0].split("#", 1)[0].rstrip()
                if not clean.strip():
                    continue
                set_match = re.match(r"^\s*@SET\s+([A-Za-z_][A-Za-z0-9_]*)\s+(.+?)\s*$", clean, re.IGNORECASE)
                if set_match:
                    value = expand_variables(set_match.group(2))
                    if value is None:
                        return "cp2k_input_unresolved_preprocessor_variable"
                    variables[set_match.group(1).casefold()] = value.strip().strip("\"'")
                    continue
                include_match = re.match(r"^\s*@INCLUDE\s+(.+?)\s*$", clean, re.IGNORECASE)
                if include_match:
                    include_value = expand_variables(include_match.group(1))
                    if include_value is None:
                        return "cp2k_input_unresolved_preprocessor_variable"
                    try:
                        include_tokens = shlex.split(include_value, posix=True)
                    except ValueError:
                        return "cp2k_input_include_syntax_invalid"
                    if len(include_tokens) != 1 or not include_tokens[0]:
                        return "cp2k_input_include_syntax_invalid"
                    include_name = include_tokens[0].replace("\\", "/")
                    if root_resolved is None:
                        return "cp2k_input_contains_unresolved_include"
                    include_relative = posixpath.normpath(posixpath.join(posixpath.dirname(relative), include_name))
                    if include_relative in {".", ""}:
                        return "cp2k_input_include_path_untrusted"
                    child_path, child_entry, error = verified_path(include_relative)
                    if error:
                        return error
                    error = visit(child_path, child_entry["relative_path"], False, depth + 1)
                    if error:
                        return error
                    continue
                expanded = expand_variables(clean)
                if expanded is None:
                    return "cp2k_input_unresolved_preprocessor_variable"
                expanded_lines.append((relative, number, expanded))
        finally:
            active.discard(relative)
        return None

    if root_resolved is not None:
        try:
            root_relative = path.resolve(strict=True).relative_to(root_resolved).as_posix()
        except (OSError, ValueError):
            return [], [], {}, "cp2k_input_source_not_in_verified_batch"
        error = visit(path, root_relative, True, 0)
    else:
        error = visit(path, path.name, True, 0)
    return (
        expanded_lines,
        sorted(included.values(), key=lambda item: item["relative_path"]),
        variables,
        error,
    )


def _cp2k_task_family_evidence(
    path: Path,
    *,
    batch_root: Path | None = None,
    batch_files: dict[str, dict[str, str]] | None = None,
    max_bytes: int = 1024 * 1024,
) -> dict[str, Any]:
    """Classify bounded CP2K input after safe, read-only same-batch preprocessing.

    Includes are accepted only when every referenced file is already registered
    in the same intake batch and its stored bytes still match its recorded hash.
    """
    locator = {"source_file_name": path.name, "evidence_type": "cp2k_input"}
    try:
        before = path.stat()
        if before.st_size > max_bytes:
            return {**locator, "calculation_family": "unknown",
                    "reason": "cp2k_input_exceeds_evidence_byte_limit", "source_size_bytes": before.st_size}
        with path.open("rb") as stream:
            payload = stream.read(max_bytes + 1)
        after = path.stat()
        if len(payload) > max_bytes:
            return {**locator, "calculation_family": "unknown",
                    "reason": "cp2k_input_exceeds_evidence_byte_limit", "source_size_bytes": len(payload)}
        if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
            return {**locator, "calculation_family": "unknown", "reason": "cp2k_input_changed_during_evidence_read"}
        source_sha = hashlib.sha256(payload).hexdigest()
        source_size = len(payload)
    except (OSError, UnicodeError) as exc:
        return {**locator, "calculation_family": "unknown",
                "reason": f"cp2k_input_unreadable:{type(exc).__name__}"}

    expanded, included_files, variables, expansion_error = _cp2k_expanded_lines(
        path,
        batch_root=batch_root,
        batch_files=batch_files,
        max_bytes=max_bytes,
    )
    base = {
        **locator,
        "source_sha256": source_sha,
        "source_size_bytes": source_size,
        "project_name": path.stem,
        "included_source_files": included_files,
        "preprocessor_variables": sorted(variables),
    }
    if expansion_error:
        reason = (
            "cp2k_input_contains_unresolved_include"
            if expansion_error == "cp2k_input_contains_unresolved_include"
            else expansion_error
        )
        return {
            **base,
            "calculation_family": "unknown",
            "classification": "inconclusive",
            "reason": reason,
        }

    clean_lines = expanded
    xas_lines = [
        (source_file, number, re.search(r"^\s*&\s*(XAS_TDP|TDP_XAS)\b", line, re.IGNORECASE).group(1).upper())
        for source_file, number, line in clean_lines
        if re.match(r"^\s*&\s*(?:XAS_TDP|TDP_XAS)\b", line, re.IGNORECASE)
    ]
    dft_lines = [
        (source_file, number) for source_file, number, line in clean_lines
        if re.match(r"^\s*&\s*DFT\b", line, re.IGNORECASE)
    ]
    run_types = [
        (source_file, number, match.group(1).upper())
        for source_file, number, line in clean_lines
        if (match := re.match(r"^\s*RUN_TYPE\s+([A-Za-z_]+)\b", line, re.IGNORECASE))
    ]
    project_names = [
        match.group(1).strip().strip("\"'")
        for _, _, line in clean_lines
        if (match := re.match(r"^\s*PROJECT\s+(.+?)\s*$", line, re.IGNORECASE))
    ]
    project_name = project_names[0] if project_names else path.stem
    base["project_name"] = project_name

    if xas_lines:
        source_file, line_number, section = xas_lines[0]
        return {
            **base,
            "calculation_family": "xas_tdp",
            "classification": "identified",
            "method": "explicit_xas_tdp_input_section",
            "source_locator": {
                "source_file_name": Path(source_file).name,
                "line_number": line_number,
                "section": section,
            },
        }
    unsupported_response_sections = [
        (source_file, number, line.strip()) for source_file, number, line in clean_lines
        if re.match(r"^\s*&\s*(?:TDDFPT|LR|RT_PROPAGATION|TDP)\b", line, re.IGNORECASE)
    ]
    if len(run_types) == 1 and run_types[0][2] in {"ENERGY", "ENERGY_FORCE"} and dft_lines and not unsupported_response_sections:
        run_file, run_line, run_type = run_types[0]
        dft_file, dft_line = dft_lines[0]
        return {
            **base,
            "calculation_family": "ground_state_dft",
            "classification": "identified",
            "method": "explicit_energy_run_type_and_dft_section_without_response_section",
            "source_locator": {
                "source_file_name": Path(run_file).name,
                "line_number": run_line,
                "keyword": "RUN_TYPE",
                "value": run_type,
                "dft_section_line": dft_line,
                "dft_source_file_name": Path(dft_file).name,
            },
        }
    return {
        **base,
        "calculation_family": "unknown",
        "classification": "inconclusive",
        "reason": "ground_state_dft_not_explicitly_established",
        "source_locator": {
            "run_type_lines": [item[1] for item in run_types],
            "dft_section_lines": [item[1] for item in dft_lines],
        },
    }

def _looks_like_cp2k_output(text: str) -> bool:
    upper = text.upper()
    return ("CP2K|" in upper or "CP2K VERSION" in upper) and (
        "PROGRAM STARTED" in upper or "GLOBAL| RUN_TYPE" in upper or "ENERGY|" in upper
    )


def _looks_like_pdos(text: str) -> bool:
    upper = text.upper()
    return "PROJECTED DOS" in upper or "PROJECTED DENSITY OF STATES" in upper


def _looks_like_force_table(text: str) -> bool:
    first = next((line.strip().lower() for line in text.splitlines()
                  if line.strip() and not line.lstrip().startswith("#")), "")
    normalized = re.sub(r"[\s;]+", ",", first)
    required = ("displacement_id", "atom_index", "force_x", "force_y", "force_z")
    return all(token in normalized for token in required)



def _looks_like_cp2k_ener(text: str) -> bool:
    """Recognize CP2K energy-trajectory candidates from the column header only.

    Numeric-row parsing and data validation belong to the pinned
    chem-scitoolkit CP2K energy reader, not inventory candidate detection.
    """
    header = " ".join(
        line.lstrip().lower() for line in text.splitlines()
        if line.lstrip().startswith("#")
    )
    required = ("step", "time[fs]", "temp[k]", "kin.", "pot.")
    return all(token in header for token in required)


def _looks_like_xyz_trajectory(path: Path) -> bool:
    """Use ASE's reader to identify two consecutive fixed-atom-count XYZ frames."""
    try:
        from ase.io import iread

        frames = iter(iread(str(path), index=slice(0, 2)))
        first = next(frames, None)
        if first is None:
            return False
        atom_count = len(first)
        if not 0 < atom_count <= 2_000_000:
            return False
        del first
        second = next(frames, None)
        return second is not None and atom_count == len(second)
    except MemoryError:
        raise
    except Exception:
        # ASE is optional; malformed or unsupported files remain ordinary XYZ candidates.
        return False


def detect_format(
    path: Path,
    header: bytes | None = None,
    registry: dict[str, Any] | None = None,
    *,
    batch_root: Path | None = None,
    batch_files: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Return a candidate format and confidence; never infer from an ambiguous suffix."""
    registry = registry or {}
    if header is None:
        with path.open("rb") as stream:
            header = stream.read(8192)
    suffix = path.suffix.lower()
    if suffix in {".opju", ".opj"} or header.startswith((b"CPYUA ", b"CPYA ")) or (suffix == ".zip" and header.startswith(b"PK")):
        from .origin_opju import probe_opju

        probe = probe_opju(path)
        if probe.get("valid"):
            detected_format = "origin_opju" if probe["format"] == "opju" else "origin_opj"
            return {
                "format_id": detected_format,
                "confidence": "content_signature",
                "method": "origin_project_probe",
                "notes": list(probe.get("warnings", [])),
            }
        if suffix in {".opju", ".opj"} or header.startswith((b"CPYUA ", b"CPYA ")):
            return {
                "format_id": "unknown",
                "confidence": "unknown",
                "method": "origin_probe_rejected",
                "notes": list(probe.get("warnings", [])),
            }
    for magic, format_id in SIGNATURES:
        if header.startswith(magic):
            return {"format_id": format_id, "confidence": "content_signature", "method": "magic_bytes", "notes": []}

    text_head = header.decode("utf-8-sig", errors="replace").lstrip()
    # Content-aware computational formats must be checked before ambiguous suffixes
    # such as .out and .cube are considered.
    if _looks_like_cp2k_input(text_head):
        return {
            "format_id": "cp2k_input",
            "confidence": "content_signature",
            "method": "cp2k_keywords",
            "notes": [],
            "calculation_family_evidence": _cp2k_task_family_evidence(path, batch_root=batch_root, batch_files=batch_files),
        }
    if _looks_like_cp2k_output(text_head):
        return {"format_id": "cp2k_output", "confidence": "content_signature", "method": "cp2k_output_markers", "notes": []}
    if _looks_like_cp2k_ener(text_head):
        return {"format_id": "cp2k_energy_trajectory", "confidence": "content_signature",
                "method": "cp2k_energy_column_header", "notes": []}
    if suffix in {".xyz", ".extxyz"} and _looks_like_xyz_trajectory(path):
        return {"format_id": "xyz_trajectory", "confidence": "content_signature",
                "method": "multi_frame_xyz_records",
                "notes": ["XYZ does not encode PBC/cell reliably; topology role, values, units and cell must be declared explicitly."]}
    if _looks_like_pdos(text_head):
        return {"format_id": "cp2k_pdos", "confidence": "content_signature", "method": "pdos_header", "notes": []}
    if _looks_like_cube(text_head):
        return {"format_id": "gaussian_cube", "confidence": "content_signature", "method": "cube_header",
                "notes": ["Density versus potential role requires explicit source metadata; it is not inferred from cube syntax."]}
    if _looks_like_force_table(text_head):
        return {"format_id": "finite_displacement_force_table", "confidence": "content_signature",
                "method": "force_table_header", "notes": []}
    if text_head.startswith("# XDI/"):
        return {"format_id": "xdi", "confidence": "content_signature", "method": "text_header", "notes": []}
    if "##JCAMP-DX=" in text_head or text_head.startswith("##TITLE="):
        return {"format_id": "jcamp_dx", "confidence": "content_signature", "method": "text_header", "notes": []}

    candidate = None
    notes: list[str] = []
    if suffix == ".xrdml":
        candidate, notes = "panalytical_xrdml", ["XML structure must be validated"]
    elif suffix == ".brml" and header.startswith(b"PK"):
        candidate, notes = "bruker_brml", ["Container members must be validated"]
    elif suffix == ".rasx" and header.startswith(b"PK"):
        candidate, notes = "rigaku_rasx", ["Container members must be validated"]
    elif suffix in {".xlsx", ".xlsm"} and header.startswith(b"PK"):
        candidate = "excel_workbook"
    elif suffix == ".zip" and header.startswith(b"PK"):
        candidate = "zip_archive"
    elif suffix in {".h5", ".hdf5", ".nxs"}:
        candidate, notes = "hdf5", ["HDF5/NeXus modality requires metadata inspection"]
    elif suffix in {".csv", ".tsv", ".txt", ".dat", ".xy", ".xye"}:
        candidate, notes = "delimited_text", ["Inspect delimiter, encoding, header, decimal convention and units"]
    elif suffix == ".wdf":
        candidate, notes = "renishaw_wdf", ["Validate WDF version and reader assurance"]
    elif suffix in {".wip", ".wid"}:
        candidate, notes = "witec_project", ["Validate project/data version and sidecars"]
    elif suffix in {".opj", ".opju"}:
        candidate, notes = "origin_opj" if suffix == ".opj" else "origin_opju", ["Expected Origin signature was not confirmed"]
    elif suffix == ".raw":
        return {"format_id": "ambiguous_raw", "confidence": "ambiguous", "method": "extension_only", "notes": ["RAW is used by unrelated instrument formats; require content/context"]}
    elif suffix == ".spc":
        return {"format_id": "galactic_spc", "confidence": "ambiguous", "method": "extension_only", "notes": ["Resolve spectroscopy/EPR variant from content and context"]}
    elif suffix == ".prj":
        return {"format_id": "athena_project_candidate", "confidence": "ambiguous", "method": "extension_only", "notes": ["PRJ is generic; confirm Athena content"]}
    elif suffix in {".0", ".1", ".2", ".3"}:
        return {"format_id": "numeric_extension_ambiguous", "confidence": "ambiguous", "method": "extension_only", "notes": ["Could be Bruker OPUS or unrelated file family"]}
    elif suffix in {".tif", ".tiff"}:
        candidate = "tiff_image"
    elif suffix == ".pdf":
        candidate = "pdf_document"
    elif suffix == ".xls" and header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        candidate = "legacy_excel"
    elif suffix in {".json", ".jsonl", ".ndjson"}:
        candidate = "json_records"
    elif suffix == ".xml":
        candidate = "xml_records"
    elif suffix in {".cif", ".mcif"}:
        candidate = "cif"
    elif suffix in {".xyz", ".extxyz"}:
        candidate = "xyz"
    elif suffix in {".mpt", ".dta"}:
        notes = ["Vendor and version signature still required"]
        candidate = "biologic_mpt" if suffix == ".mpt" else "gamry_dta"

    if candidate:
        registered = {entry.get("format_id"): entry for entry in registry.get("formats", [])}
        status = registered.get(candidate, {}).get("adapter_status", "unregistered")
        confidence = "extension_and_container" if notes and header.startswith(b"PK") else "extension_candidate"
        return {"format_id": candidate, "confidence": confidence, "method": "extension_or_container", "adapter_status": status, "notes": notes}

    return {"format_id": "unknown", "confidence": "unknown", "method": "none", "notes": ["No registered signature or safe extension candidate"]}

def inventory_directory(
    root: str | Path,
    *,
    registry_path: str | Path | None = None,
    hash_files: bool = True,
    ignored_dirs: Iterable[str] = DEFAULT_IGNORED_DIRS,
    exclude_globs: Iterable[str] = (),
    exclude_paths: Iterable[str | Path] = (),
) -> list[dict[str, Any]]:
    """Inventory recursively without following symlinks or modifying inputs."""
    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        raise NotADirectoryError(f"inventory root is not a directory: {base}")
    registry = _load_registry(Path(registry_path)) if registry_path else {}
    ignored = set(ignored_dirs)
    patterns = tuple(exclude_globs)
    excluded = {Path(p).expanduser().resolve() for p in exclude_paths}
    registered_by_path: dict[str, dict[str, Any]] = {}
    artifact_dir = base / "registry" / "artifacts"
    if artifact_dir.is_dir() and not artifact_dir.is_symlink():
        for record_path in sorted(artifact_dir.glob("*.json")):
            if record_path.is_symlink():
                continue
            try:
                artifact_record = json.loads(record_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            stored = artifact_record.get("stored_relative_path") or artifact_record.get("relative_path")
            if isinstance(stored, str) and stored:
                registered_by_path[PurePosixPath(stored.replace("\\", "/")).as_posix()] = artifact_record
    batch_cache: dict[str, tuple[Path, dict[str, dict[str, str]]]] = {}
    records: list[dict[str, Any]] = []

    for current, dirnames, filenames in os.walk(base, topdown=True, followlinks=False):
        current_path = Path(current)
        dirnames[:] = sorted(n for n in dirnames if n not in ignored and not (current_path / n).is_symlink())
        for name in sorted(filenames):
            path = current_path / name
            relative = path.relative_to(base).as_posix()
            if path.resolve(strict=False) in excluded or any(fnmatch.fnmatch(relative, p) for p in patterns):
                continue
            if path.is_symlink():
                records.append({"schema_version": SCHEMA_VERSION, "artifact_id": None, "relative_path": relative,
                                "kind": "symlink", "size_bytes": None, "sha256": None,
                                "format": {"format_id": "not_read", "confidence": "not_applicable", "method": "symlink", "notes": ["Target not followed"]},
                                "status": "SYMLINK_NOT_FOLLOWED"})
                continue
            try:
                stat = path.stat()
                if not path.is_file():
                    continue
                with path.open("rb") as stream:
                    header = stream.read(8192)
                registered = registered_by_path.get(relative)
                if registered and registered.get("format_id") == "cp2k_input" and registered.get("batch_id"):
                    batch_key = str(registered["batch_id"])
                    if batch_key not in batch_cache:
                        try:
                            batch_cache[batch_key] = registered_batch_files(base, batch_key)
                        except (OSError, ValueError):
                            batch_cache[batch_key] = (base, {})
                    batch_root, batch_files = batch_cache[batch_key]
                    fmt = {
                        "format_id": "cp2k_input",
                        "confidence": "registered_artifact",
                        "method": "registered_artifact_format",
                        "notes": [],
                        "calculation_family_evidence": _cp2k_task_family_evidence(
                            path, batch_root=batch_root, batch_files=batch_files
                        ),
                    }
                else:
                    fmt = detect_format(path, header, registry)
                digest = sha256_file(path) if hash_files else None
                records.append({"schema_version": SCHEMA_VERSION,
                                "artifact_id": f"ART-{digest[:16]}" if digest else None,
                                "relative_path": relative, "kind": "file", "size_bytes": stat.st_size,
                                "modified_time": stat.st_mtime, "sha256": digest, "format": fmt,
                                "status": "HASHED" if hash_files else "INVENTORIED"})
            except OSError as exc:
                records.append({"schema_version": SCHEMA_VERSION, "artifact_id": None, "relative_path": relative,
                                "kind": "file", "size_bytes": None, "sha256": None,
                                "format": {"format_id": "unknown", "confidence": "unknown", "method": "read_error", "notes": [str(exc)]},
                                "status": "READ_ERROR"})

    by_hash: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        if record.get("sha256"):
            by_hash[record["sha256"]].append(record)
    for digest, group in by_hash.items():
        if len(group) > 1:
            canonical = sorted(group, key=lambda item: item["relative_path"])[0]
            for duplicate in group:
                duplicate["exact_duplicate_group"] = digest
                duplicate["canonical_relative_path"] = canonical["relative_path"]

    return sorted(records, key=lambda item: item["relative_path"])

def write_jsonl(records: Iterable[dict[str, Any]], output: str | Path) -> Path:
    target = Path(output).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    temporary.replace(target)
    return target

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--registry", type=Path, default=Path(__file__).resolve().parents[2] / "registries" / "formats.json")
    parser.add_argument("--no-hash", action="store_true")
    parser.add_argument("--exclude-dir", action="append", default=[])
    parser.add_argument("--exclude-glob", action="append", default=[])
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    output = args.output.expanduser().resolve()
    try:
        rel = output.relative_to(root)
    except ValueError:
        rel = None
    if rel and any(part.lower() in {"raw", "original_received"} for part in rel.parts[:-1]):
        parser.error("inventory output must not be written inside an original/raw directory")
    if output.exists():
        parser.error("refusing to overwrite an existing file; choose a new output path")
    records = inventory_directory(root, registry_path=args.registry, hash_files=not args.no_hash,
                                  ignored_dirs=DEFAULT_IGNORED_DIRS.union(args.exclude_dir),
                                  exclude_globs=args.exclude_glob, exclude_paths=[output])
    write_jsonl(records, output)
    summary = {"root": str(root), "output": str(output), "files": len(records),
               "hashed": sum(x["status"] == "HASHED" for x in records),
               "ambiguous": sum(x.get("format", {}).get("confidence") == "ambiguous" for x in records),
               "unknown": sum(x.get("format", {}).get("confidence") == "unknown" for x in records),
               "read_errors": sum(x["status"] == "READ_ERROR" for x in records)}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if summary["read_errors"] else 0

if __name__ == "__main__":
    raise SystemExit(main())
