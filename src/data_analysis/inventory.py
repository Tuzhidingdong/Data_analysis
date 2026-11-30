"""Deterministic inventory and conservative identification of research files."""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = "1.0.0"
DEFAULT_IGNORED_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache"}
SIGNATURES = (
    (b"%PDF-", "pdf_document"),
    (b"CPYUA", "origin_opju"),
    (b"CPYA", "origin_opj"),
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


def _cp2k_task_family_evidence(path: Path, *, max_bytes: int = 1024 * 1024) -> dict[str, Any]:
    """Classify only an explicit, bounded CP2K input; never infer from a PDOS filename.

    XAS_TDP is a DFT subsection rather than a RUN_TYPE, so ENERGY alone is not
    sufficient evidence of ground-state Kohn-Sham semantics.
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
        text = payload.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return {**locator, "calculation_family": "unknown",
                "reason": f"cp2k_input_unreadable:{type(exc).__name__}"}

    clean_lines = []
    for number, raw in enumerate(text.splitlines(), start=1):
        clean = raw.split("!", 1)[0].split("#", 1)[0].rstrip()
        clean_lines.append((number, clean))
    include_lines = [
        (number, line.strip()) for number, line in clean_lines
        if re.match(r"^\s*@INCLUDE\b", line, re.IGNORECASE)
    ]
    xas_lines = [
        (number, re.search(r"^\s*&\s*(XAS_TDP|TDP_XAS)\b", line, re.IGNORECASE).group(1).upper())
        for number, line in clean_lines
        if re.match(r"^\s*&\s*(?:XAS_TDP|TDP_XAS)\b", line, re.IGNORECASE)
    ]
    dft_lines = [number for number, line in clean_lines
                 if re.match(r"^\s*&\s*DFT\b", line, re.IGNORECASE)]
    run_types = [
        (number, match.group(1).upper())
        for number, line in clean_lines
        if (match := re.match(r"^\s*RUN_TYPE\s+([A-Za-z_]+)\b", line, re.IGNORECASE))
    ]
    project_names = [
        match.group(1).strip().strip("\"'")
        for _, line in clean_lines
        if (match := re.match(r"^\s*PROJECT\s+(.+?)\s*$", line, re.IGNORECASE))
    ]
    source_sha = hashlib.sha256(payload).hexdigest()
    project_name = project_names[0] if project_names else path.stem
    base = {
        **locator,
        "source_sha256": source_sha,
        "source_size_bytes": len(payload),
        "project_name": project_name,
    }
    if xas_lines:
        line_number, section = xas_lines[0]
        return {
            **base,
            "calculation_family": "xas_tdp",
            "classification": "identified",
            "method": "explicit_xas_tdp_input_section",
            "source_locator": {"line_number": line_number, "section": section},
        }
    if include_lines:
        return {
            **base,
            "calculation_family": "unknown",
            "classification": "inconclusive",
            "reason": "cp2k_input_contains_unresolved_include",
            "source_locator": {"line_number": include_lines[0][0]},
        }
    unsupported_response_sections = [
        (number, line.strip()) for number, line in clean_lines
        if re.match(r"^\s*&\s*(?:TDDFPT|LR|RT_PROPAGATION|TDP)\b", line, re.IGNORECASE)
    ]
    if len(run_types) == 1 and run_types[0][1] in {"ENERGY", "ENERGY_FORCE"} and dft_lines and not unsupported_response_sections:
        return {
            **base,
            "calculation_family": "ground_state_dft",
            "classification": "identified",
            "method": "explicit_energy_run_type_and_dft_section_without_response_section",
            "source_locator": {"line_number": run_types[0][0], "keyword": "RUN_TYPE",
                               "value": run_types[0][1], "dft_section_line": dft_lines[0]},
        }
    return {
        **base,
        "calculation_family": "unknown",
        "classification": "inconclusive",
        "reason": "ground_state_dft_not_explicitly_established",
        "source_locator": {"run_type_lines": [item[0] for item in run_types],
                           "dft_section_lines": dft_lines},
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


def detect_format(path: Path, header: bytes | None = None, registry: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a candidate format and confidence; never infer from an ambiguous suffix."""
    registry = registry or {}
    if header is None:
        with path.open("rb") as stream:
            header = stream.read(8192)
    suffix = path.suffix.lower()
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
            "calculation_family_evidence": _cp2k_task_family_evidence(path),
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
