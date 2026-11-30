"""Small registry-backed DFT reader router.

The router calls existing readers (cp2k-input-tools, cp2k-output-tools, ASE,
or Python's csv module). It does not reimplement CP2K parsing algorithms.
"""
from __future__ import annotations

import csv
import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any, Mapping

from .inventory import detect_format

_REGISTRY_DIR = Path(__file__).resolve().parents[2] / "registries"


def _load_registry(name: str) -> dict[str, Any]:
    path = _REGISTRY_DIR / name
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"invalid registry object: {path}")
    return payload


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        return False


def _version(package: str | None, fallback: str | None = None) -> str:
    if package:
        try:
            return importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            pass
    return fallback or "unknown"


def _reader_availability(reader: Mapping[str, Any], format_id: str) -> tuple[bool, str, str | None]:
    reader_id = str(reader.get("reader_id", ""))
    package = reader.get("package")
    if reader_id == "python-csv":
        return True, "Python standard library csv module is available", None
    if reader_id == "cp2k-input-tools":
        if _module_available("cp2k_input_tools"):
            return True, "cp2k-input-tools Python parser module is importable", None
        executable = shutil.which("cp2klint")
        if executable:
            return True, "cp2klint fallback executable is available", executable
        return False, "optional cp2k-input-tools module and cp2klint executable are unavailable", None
    if reader_id == "stdlib-cp2k-out" and format_id == "cp2k_output":
        return True, "built-in standard-library CP2K .out parser is available", None
    if reader_id == "cp2k-pdos-native" and format_id == "cp2k_pdos":
        return True, "built-in CP2K PDOS parser is available (no optional dependency)", None
    if reader_id == "cp2k-output-tools":
        if format_id == "cp2k_pdos":
            executable = shutil.which("cp2k_pdos")
            if executable:
                return True, "cp2k_pdos executable is available", executable
            return False, "optional cp2k-output-tools CLI cp2k_pdos is not on PATH", None
        if _module_available("cp2k_output_tools"):
            return True, "cp2k_output_tools Python module is importable", None
        return False, "optional cp2k-output-tools Python module is not installed", None
    if reader_id == "ase":
        if _module_available("ase"):
            return True, "ASE Python module is importable", None
        return False, "optional ASE package is not installed", None
    if reader_id == "pandas":
        if _module_available("pandas"):
            return True, "pandas Python module is importable", None
        return False, "optional pandas package is not installed", None
    if package and _module_available(str(package).replace("-", "_")):
        return True, f"optional module {package} is importable", None
    status = str(reader.get("status", "candidate"))
    return False, f"reader is registered with status {status}, but no executable adapter is available", None


def list_dft_readers(format_id: str | None = None) -> list[dict[str, Any]]:
    """List registered readers and their current local availability."""
    formats = _load_registry("formats.json").get("formats", [])
    readers = _load_registry("readers.json").get("readers", [])
    format_map = {item.get("format_id"): item for item in formats}
    reader_map = {item.get("reader_id"): item for item in readers}
    selected = [format_map[format_id]] if format_id in format_map else (
        [] if format_id else [item for item in formats if str(item.get("format_id", "")).startswith(("cp2k_", "gaussian_cube", "finite_displacement_"))]
    )
    output = []
    for fmt in selected:
        fid = str(fmt.get("format_id"))
        for reader_id in fmt.get("reader_candidates", []):
            reader = reader_map.get(reader_id)
            if not reader:
                output.append({
                    "format_id": fid, "reader_id": reader_id, "registered_status": "missing",
                    "available": False, "availability_reason": "reader is referenced but absent from readers.json",
                })
                continue
            available, reason, executable = _reader_availability(reader, fid)
            output.append({
                "format_id": fid,
                "reader_id": reader_id,
                "registered_status": reader.get("status", "candidate"),
                "available": available,
                "availability_reason": reason,
                "executable": executable,
                "package": reader.get("package"),
                "package_version": _version(reader.get("package"), reader.get("package_version")),
                "capabilities": reader.get("capabilities", []),
                "limits": reader.get("limits", []),
            })
    return output


def _result(
    *,
    status: str,
    source: Path,
    digest: str,
    detection: dict[str, Any],
    reader_id: str | None = None,
    reader_version: str | None = None,
    data: Any = None,
    warnings: list[str] | None = None,
    error: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "status": status,
        "format_id": detection.get("format_id"),
        "format_detection": detection,
        "reader_id": reader_id,
        "reader_version": reader_version,
        "source_path": str(source),
        "source_sha256": digest,
        "data": data,
        "warnings": list(warnings or []),
        "error": error,
        **extra,
    }


def _read_force_table(path: Path, *, max_records: int, force_unit: str | None) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as sample_stream:
        sample = sample_stream.read(8192)
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
    except csv.Error:
        dialect = csv.excel_tab if "\t" in sample.splitlines()[0] else csv.excel
    rows = []
    total = 0
    unit_values: set[str] = set()
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, dialect=dialect)
        if not reader.fieldnames:
            raise ValueError("force table has no header")
        name_map = {str(name).strip().lower().replace(" ", "_"): name for name in reader.fieldnames if name}
        required = ("displacement_id", "atom_index", "force_x", "force_y", "force_z")
        missing = [name for name in required if name not in name_map]
        if missing:
            raise ValueError(f"force table is missing required columns: {missing}")
        unit_column = name_map.get("force_unit") or name_map.get("unit")
        for row_number, row in enumerate(reader, start=2):
            if not row or all(value in (None, "") for value in row.values()):
                continue
            total += 1
            try:
                atom_index = int(str(row[name_map["atom_index"]]).strip())
                vector = [float(str(row[name_map[key]]).strip()) for key in ("force_x", "force_y", "force_z")]
                if atom_index < 0 or not all(math.isfinite(value) for value in vector):
                    raise ValueError("atom_index must be non-negative and force values finite")
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid force record at data row {row_number}: {exc}") from exc
            unit = str(row.get(unit_column, "")).strip() if unit_column else ""
            if unit:
                unit_values.add(unit)
            if len(rows) < max_records:
                rows.append({
                    "displacement_id": str(row[name_map["displacement_id"]]).strip(),
                    "atom_index": atom_index,
                    "force_x": vector[0],
                    "force_y": vector[1],
                    "force_z": vector[2],
                    "force_unit": unit or force_unit,
                })
    if total == 0:
        raise ValueError("force table contains no data records")
    if len(unit_values) > 1:
        raise ValueError("force table mixes multiple force units")
    declared_unit = next(iter(unit_values), None) or force_unit
    warnings = [] if declared_unit else ["Force unit is not declared; values are preserved without unit conversion."]
    return {
        "columns": list(name_map),
        "row_count": total,
        "records": rows,
        "omitted_record_count": max(0, total - len(rows)),
        "units": {"force": declared_unit} if declared_unit else {},
        "warnings": warnings,
    }


def read_dft_file(
    path: str | Path,
    *,
    format_id: str | None = None,
    reader_id: str | None = None,
    force_unit: str | None = None,
    max_records: int = 2000,
    timeout_seconds: int = 120,
    pdos_sigma_hartree: float = 0.02,
    pdos_step_hartree: float = 0.001,
) -> dict[str, Any]:
    """Read one recognized DFT artifact using its registered reader, without guessing."""
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        return {
            "schema_version": "1.0.0", "status": "source_unavailable", "source_path": str(source),
            "error": f"input file does not exist or is not a regular file: {source}", "data": None, "warnings": [],
        }
    if max_records < 1 or timeout_seconds < 1:
        raise ValueError("max_records and timeout_seconds must be positive")
    if not math.isfinite(pdos_sigma_hartree) or not math.isfinite(pdos_step_hartree) or pdos_sigma_hartree <= 0 or pdos_step_hartree <= 0:
        raise ValueError("PDOS sigma and energy step must be positive and finite")
    detection = detect_format(source)
    detected_id = detection.get("format_id")
    if detection.get("confidence") in {"unknown", "ambiguous"} or not detected_id:
        return _result(
            status="unsupported_format", source=source, digest=_sha256(source), detection=detection,
            error="file content does not identify a supported DFT format",
        )
    if format_id and format_id != detected_id:
        return _result(
            status="unsupported_format", source=source, digest=_sha256(source), detection=detection,
            error=f"requested format_id {format_id!r} does not match detected format {detected_id!r}",
        )

    format_entries = _load_registry("formats.json").get("formats", [])
    readers = _load_registry("readers.json").get("readers", [])
    fmt = next((item for item in format_entries if item.get("format_id") == detected_id), None)
    if not fmt:
        return _result(
            status="unsupported_format", source=source, digest=_sha256(source), detection=detection,
            error=f"format {detected_id!r} is not present in formats.json",
        )
    reader_map = {item.get("reader_id"): item for item in readers}
    candidates = list(fmt.get("reader_candidates", []))
    if reader_id:
        if reader_id not in candidates:
            return _result(
                status="unsupported_format", source=source, digest=_sha256(source), detection=detection,
                reader_id=reader_id, error=f"reader {reader_id!r} is not registered for {detected_id!r}",
            )
        ordered = [reader_id]
    else:
        ordered = candidates
    available = []
    checks = []
    for candidate in ordered:
        descriptor = reader_map.get(candidate)
        if not descriptor:
            continue
        is_available, reason, executable = _reader_availability(descriptor, str(detected_id))
        checks.append({"reader_id": candidate, "available": is_available, "reason": reason})
        if is_available:
            available.append((candidate, descriptor, executable))
    if not available:
        return _result(
            status="reader_unavailable", source=source, digest=_sha256(source), detection=detection,
            reader_id=reader_id, error="no registered reader is currently available",
            candidates=checks,
        )

    selected_id, descriptor, executable = available[0]
    package = descriptor.get("package")
    reader_version = _version(package, descriptor.get("package_version"))
    try:
        if selected_id == "python-csv" and detected_id == "finite_displacement_force_table":
            data = _read_force_table(source, max_records=max_records, force_unit=force_unit)
            return _result(
                status="parsed", source=source, digest=_sha256(source), detection=detection,
                reader_id=selected_id, reader_version="Python standard library",
                data=data, warnings=data.pop("warnings", []),
            )

        if selected_id == "cp2k-input-tools" and detected_id == "cp2k_input":
            if executable is None:
                module = importlib.import_module("cp2k_input_tools.parser")
                parser_class = getattr(module, "CP2KInputParser")
                parser = parser_class(base_dir=str(source.parent))
                with source.open("r", encoding="utf-8", errors="replace") as stream:
                    parsed_tree = parser.parse(stream)
                return _result(
                    status="parsed", source=source, digest=_sha256(source), detection=detection,
                    reader_id=selected_id, reader_version=reader_version,
                    data={"syntax_valid": True, "parsed_tree": parsed_tree},
                    warnings=[],
                )
            command = [str(executable), "--base-dir", str(source.parent), str(source)]
            completed = subprocess.run(
                command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout_seconds, check=False, shell=False,
            )
            status = "validated" if completed.returncode == 0 else "parse_failed"
            return _result(
                status=status, source=source, digest=_sha256(source), detection=detection,
                reader_id=selected_id, reader_version=reader_version,
                data={"syntax_valid": completed.returncode == 0, "parsed_tree": None, "returncode": completed.returncode},
                error=None if completed.returncode == 0 else "cp2klint rejected the CP2K input",
                warnings=["cp2klint fallback validates syntax but does not return the parsed CP2K tree."] if status == "validated" else [],
                stdout=completed.stdout, stderr=completed.stderr, command=command,
            )

        if selected_id == "stdlib-cp2k-out" and detected_id == "cp2k_output":
            parser_module = importlib.import_module(".cp2k_scf", package=__package__)
            data = parser_module.parse_cp2k_output(source)
            return _result(
                status="parsed", source=source, digest=_sha256(source), detection=detection,
                reader_id=selected_id, reader_version=parser_module.PARSER_VERSION,
                data=data, warnings=data.get("warnings", []),
            )

        if selected_id == "cp2k-pdos-native" and detected_id == "cp2k_pdos":
            from .cp2k_pdos import PARSER_VERSION, parse_cp2k_pdos

            data = parse_cp2k_pdos(source)
            return _result(
                status="parsed", source=source, digest=_sha256(source), detection=detection,
                reader_id=selected_id, reader_version=PARSER_VERSION,
                data=data, warnings=data.get("warnings", []),
            )

        if selected_id == "cp2k-output-tools" and detected_id == "cp2k_output":
            package_module = importlib.import_module("cp2k_output_tools")
            parser = importlib.import_module("cp2k_output_tools.parser")
            blocks_api = importlib.import_module("cp2k_output_tools.blocks")
            content = source.read_text(encoding="utf-8", errors="replace")
            program_info_matcher = blocks_api.match_program_info

            def _bounded_program_info_matcher(text: str):
                # regex 2023.10.3 raises TypeError when endpos exceeds len(text).
                return program_info_matcher(text, end=len(text))

            matchers = [
                _bounded_program_info_matcher if matcher is program_info_matcher else matcher
                for matcher in blocks_api.builtin_matchers
            ]
            matches = list(parser.parse_iter_blocks(content, matchers=matchers, key_mangling=True))
            if not matches:
                return _result(
                    status="parse_failed", source=source, digest=_sha256(source), detection=detection,
                    reader_id=selected_id, reader_version=getattr(package_module, "__version__", reader_version),
                    error="cp2k-output-tools found no recognized output blocks",
                )
            blocks = [
                {"data": match.data, "spans": [list(span) for span in match.spans]}
                for match in matches
            ]
            return _result(
                status="parsed", source=source, digest=_sha256(source), detection=detection,
                reader_id=selected_id, reader_version=getattr(package_module, "__version__", reader_version),
                data={"block_count": len(blocks), "blocks": blocks},
            )

        if selected_id == "cp2k-output-tools" and detected_id == "cp2k_pdos":
            command = [str(executable), "--sigma", str(pdos_sigma_hartree), "--de", str(pdos_step_hartree), str(source)]
            completed = subprocess.run(
                command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout_seconds, check=False, shell=False,
            )
            if completed.returncode != 0:
                return _result(
                    status="parse_failed", source=source, digest=_sha256(source), detection=detection,
                    reader_id=selected_id, reader_version=reader_version,
                    error="cp2k_pdos could not normalize the PDOS file",
                    stderr=completed.stderr, returncode=completed.returncode,
                )
            lines = [line.split() for line in completed.stdout.splitlines() if line.strip()]
            if len(lines) < 2 or len(lines[0]) < 2 or lines[0][0] != "Energy_[eV]":
                raise ValueError("cp2k_pdos returned no recognizable Energy_[eV] table")
            headers = lines[0]
            rows = []
            previous_energy = float("-inf")
            for number, fields in enumerate(lines[1:], start=2):
                if len(fields) != len(headers):
                    raise ValueError(f"PDOS row {number} has {len(fields)} fields; expected {len(headers)}")
                values = [float(value) for value in fields]
                if not all(math.isfinite(value) for value in values):
                    raise ValueError(f"PDOS row {number} contains non-finite values")
                if values[0] <= previous_energy:
                    raise ValueError("PDOS energy grid is not strictly increasing")
                previous_energy = values[0]
                if len(rows) < max_records:
                    rows.append(values)
            return _result(
                status="parsed", source=source, digest=_sha256(source), detection=detection,
                reader_id=selected_id, reader_version=reader_version,
                data={
                    "columns": headers, "row_count": len(lines) - 1, "rows": rows,
                    "omitted_record_count": max(0, len(lines) - 1 - len(rows)),
                    "energy_unit": "eV", "energy_alignment": "E_minus_Efermi",
                    "broadening": {"sigma_hartree": pdos_sigma_hartree, "step_hartree": pdos_step_hartree},
                    "warnings": ["Energy values are relative to the Fermi energy; no vacuum alignment is inferred."],
                },
                warnings=["PDOS values are normalized relative to the Fermi energy; no vacuum alignment is inferred."],
                stderr=completed.stderr,
            )

        if selected_id == "ase" and detected_id == "gaussian_cube":
            cube_module = importlib.import_module("ase.io.cube")
            read_cube_data = getattr(cube_module, "read_cube_data")
            values, atoms = read_cube_data(str(source))
            symbols = atoms.get_chemical_symbols() if hasattr(atoms, "get_chemical_symbols") else []
            array_shape = tuple(int(item) for item in getattr(values, "shape", ()))
            return _result(
                status="parsed", source=source, digest=_sha256(source), detection=detection,
                reader_id=selected_id, reader_version=_version("ase"),
                data={
                    "grid_shape": array_shape,
                    "atom_count": len(atoms) if hasattr(atoms, "__len__") else None,
                    "chemical_symbols": symbols,
                    "field_role": None,
                    "warnings": ["Cube syntax does not identify density versus potential; supply the physical field role separately."],
                },
                warnings=["Cube field was read by ASE; physical field role and coordinate metadata remain caller-supplied."],
            )

        return _result(
            status="unsupported_format", source=source, digest=_sha256(source), detection=detection,
            reader_id=selected_id, reader_version=reader_version,
            error=f"reader {selected_id!r} is registered but has no adapter for {detected_id!r}",
        )
    except (FileNotFoundError, ImportError, ModuleNotFoundError) as exc:
        return _result(
            status="reader_unavailable", source=source, digest=_sha256(source), detection=detection,
            reader_id=selected_id, reader_version=reader_version, error=str(exc),
        )
    except subprocess.TimeoutExpired:
        return _result(
            status="parse_failed", source=source, digest=_sha256(source), detection=detection,
            reader_id=selected_id, reader_version=reader_version,
            error=f"reader timed out after {timeout_seconds} seconds",
        )
    except Exception as exc:
        return _result(
            status="parse_failed", source=source, digest=_sha256(source), detection=detection,
            reader_id=selected_id, reader_version=reader_version, error=f"{type(exc).__name__}: {exc}",
        )
