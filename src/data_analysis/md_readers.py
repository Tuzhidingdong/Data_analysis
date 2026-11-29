"""Narrow, streaming readers for CP2K MD energy and XYZ trajectory files."""
from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import math
from pathlib import Path
from typing import Any, Iterator

from .artifact_store import resolve_artifact_path
from .inventory import detect_format, sha256_file

CHEM_SCI_TOOLKIT_SOURCE_SHA = "87a061b309bbb9fdf4461d2d1d2873dbfd8681fb"
MAX_ENER_FILE_BYTES = 16 * 1024 * 1024


class MDReaderUnavailable(RuntimeError):
    """Raised when an optional maintained reader is not installed."""


def _distribution_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "not-installed"


def list_md_readers() -> list[dict[str, Any]]:
    """Read MD reader definitions from the shared registry and probe local availability."""
    registry_path = Path(__file__).resolve().parents[2] / "registries" / "readers.json"
    payload = json.loads(registry_path.read_text(encoding="utf-8"))
    registered = {
        entry.get("reader_id"): entry
        for entry in payload.get("readers", [])
        if isinstance(entry, dict)
    }
    modules = {
        "chem-scitoolkit-cp2k-energy": "my_sci_toolkit.simulation.cp2k.parser",
        "ase-xyz": "ase.io",
        "MDAnalysis-xyz": "MDAnalysis",
    }
    selected = []
    for reader_id, module in modules.items():
        reader = registered.get(reader_id)
        if reader is None:
            selected.append({
                "reader_id": reader_id,
                "available": False,
                "registered_status": "missing",
                "availability_reason": "reader entry is missing from registries/readers.json",
                "module": module,
            })
            continue
        package = str(reader.get("package") or reader_id)
        try:
            available = importlib.util.find_spec(module) is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            available = False
        item = dict(reader)
        item.update({
            "module": module,
            "package_version": _distribution_version(package),
            "available": available,
            "registered_status": reader.get("status", "candidate") if available else "unavailable",
            "availability_reason": (
                f"{module} is importable" if available
                else f"optional module {module} is not installed"
            ),
        })
        selected.append(item)
    return selected


def _load_cp2k_energy_parser():
    try:
        from my_sci_toolkit.simulation.cp2k.parser import read_cp2k_energy_trajectory
    except (ImportError, ModuleNotFoundError) as exc:
        raise MDReaderUnavailable(
            "chem-scitoolkit is unavailable; install the Data_analysis md extra to read CP2K .ener files"
        ) from exc
    return read_cp2k_energy_trajectory


def read_cp2k_energy_artifact(
    project_root: str | Path,
    artifact_id: str,
    *,
    max_file_bytes: int = MAX_ENER_FILE_BYTES,
) -> dict[str, Any]:
    """Read a registered CP2K .ener artifact via chem-scitoolkit's maintained parser.

    A hard input-size limit bounds the pandas-backed upstream parser's peak memory.
    The much larger CP2K .out file is deliberately not accepted by this reader.
    """
    path = resolve_artifact_path(project_root, artifact_id)
    digest_before = sha256_file(path)
    if max_file_bytes <= 0:
        raise ValueError("max_file_bytes must be a positive integer")
    if path.stat().st_size > max_file_bytes:
        raise ValueError(
            f"RESOURCE_LIMIT: .ener input is {path.stat().st_size} bytes; limit is {max_file_bytes}"
        )
    detection = detect_format(path)
    if detection.get("format_id") != "cp2k_energy_trajectory":
        raise ValueError(f"UNSUPPORTED_FORMAT: expected CP2K .ener content, detected {detection.get('format_id')}")
    parser = _load_cp2k_energy_parser()
    time_ps, temperature_k, total_energy_hartree = parser(path)
    time_values = [float(value) for value in time_ps]
    temp_values = [float(value) for value in temperature_k]
    energy_values = [float(value) for value in total_energy_hartree]
    if not time_values or not (len(time_values) == len(temp_values) == len(energy_values)):
        raise ValueError("CORRUPT_INPUT: CP2K energy columns are empty or have different lengths")
    if not all(math.isfinite(value) for value in time_values + temp_values + energy_values):
        raise ValueError("CORRUPT_INPUT: CP2K energy trajectory contains non-finite values")
    if any(b <= a for a, b in zip(time_values, time_values[1:])):
        raise ValueError("CORRUPT_INPUT: CP2K time values must be strictly increasing")
    digest_after = sha256_file(path)
    if digest_before != digest_after:
        raise ValueError("ARTIFACT_CHANGED_DURING_READ: source SHA-256 changed during parsing")
    return {
        "status": "parsed",
        "format_id": "cp2k_energy_trajectory",
        "artifact_id": artifact_id,
        "source_sha256": digest_after,
        "reader_id": "chem-scitoolkit-cp2k-energy",
        "reader_version": _distribution_version("chem-scitoolkit"),
        "reader_source_sha": CHEM_SCI_TOOLKIT_SOURCE_SHA,
        "n_records": len(time_values),
        "time_ps": time_values,
        "temperature_K": temp_values,
        "total_energy_hartree": energy_values,
        "units": {"time": "ps", "temperature": "K", "total_energy": "hartree"},
        "limitations": [
            f"Upstream pandas reader is bounded by max_file_bytes={max_file_bytes}.",
            "This is parsing and packaging only; no thermodynamic or trajectory QC is implied.",
        ],
    }


def _load_ase_iread():
    try:
        from ase.io import iread
    except (ImportError, ModuleNotFoundError) as exc:
        raise MDReaderUnavailable("ASE is unavailable; install the Data_analysis md extra to read XYZ trajectories") from exc
    return iread



def _cell_dimensions_from_atoms(atoms: Any) -> list[float] | None:
    """Read cell lengths/angles from extended-XYZ metadata without inventing defaults."""
    cell = getattr(atoms, "cell", None)
    if cell is None:
        return None
    matrix = getattr(cell, "array", cell)
    try:
        rows = matrix.tolist()
    except AttributeError:
        try:
            rows = [list(vector) for vector in matrix]
        except TypeError as exc:
            raise ValueError("CORRUPT_INPUT: invalid extended-XYZ cell matrix") from exc
    if len(rows) != 3 or any(len(vector) != 3 for vector in rows):
        raise ValueError("CORRUPT_INPUT: extended-XYZ cell must be a 3x3 matrix")
    vectors = [[float(value) for value in vector] for vector in rows]
    lengths = [math.sqrt(sum(value * value for value in vector)) for vector in vectors]
    if max(lengths, default=0.0) < 1e-10:
        return None
    if min(lengths, default=0.0) < 1e-10:
        raise ValueError("CORRUPT_INPUT: extended-XYZ cell is incomplete or singular")

    def angle(first, second):
        dot = sum(a * b for a, b in zip(first, second))
        cosine = dot / (math.sqrt(sum(a * a for a in first)) * math.sqrt(sum(b * b for b in second)))
        return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))

    alpha = angle(vectors[1], vectors[2])
    beta = angle(vectors[0], vectors[2])
    gamma = angle(vectors[0], vectors[1])
    return lengths + [alpha, beta, gamma]


def iter_cp2k_xyz_frames(
    path: str | Path,
    *,
    trajectory_role: str,
    value_unit: str,
) -> Iterator[dict[str, Any]]:
    """Yield XYZ frames one at a time using ASE; role and units must be explicit.

    For force-only CP2K XYZ files, where the three numeric columns encode force
    vectors, callers must explicitly set trajectory_role='forces'. Extended XYZ
    files with a named forces property use that property instead.
    """
    source = Path(path)
    if trajectory_role not in {"positions", "forces"}:
        raise ValueError("trajectory_role must be explicitly set to 'positions' or 'forces'")
    if not isinstance(value_unit, str) or not value_unit.strip():
        raise ValueError("value_unit is required; units are never inferred")
    detection = detect_format(source)
    if detection.get("format_id") != "xyz_trajectory":
        raise ValueError(f"UNSUPPORTED_FORMAT: expected a multi-frame XYZ trajectory, detected {detection.get('format_id')}")
    iread = _load_ase_iread()
    expected_symbols = None
    for frame_index, atoms in enumerate(iread(str(source), index=":", format="extxyz")):
        symbols = list(atoms.get_chemical_symbols())
        if expected_symbols is None:
            expected_symbols = symbols
        elif symbols != expected_symbols:
            raise ValueError(f"TOPOLOGY_CHANGED: atom count/order changed at frame {frame_index}")
        if trajectory_role == "positions":
            values = atoms.get_positions()
            field = "positions"
            field_source = "xyz_coordinate_columns"
        else:
            force_property = getattr(atoms, "arrays", {}).get("forces")
            if force_property is not None:
                values = force_property
                field_source = "extxyz_forces_property"
            else:
                values = atoms.get_positions()
                field_source = "xyz_coordinate_columns_declared_as_forces"
            field = "forces"
        if getattr(values, "shape", None) != (len(symbols), 3):
            raise ValueError(f"CORRUPT_INPUT: {field} array shape is invalid at frame {frame_index}")
        try:
            vectors = values.tolist()
            if not all(math.isfinite(float(component)) for vector in vectors for component in vector):
                raise ValueError(f"CORRUPT_INPUT: non-finite {field} values at frame {frame_index}")
        except (AttributeError, TypeError, ValueError) as exc:
            if isinstance(exc, ValueError) and str(exc).startswith("CORRUPT_INPUT"):
                raise
            raise ValueError(f"CORRUPT_INPUT: invalid {field} values at frame {frame_index}") from exc
        cell_dimensions = _cell_dimensions_from_atoms(atoms)
        embedded_pbc = None
        if cell_dimensions is not None:
            try:
                embedded_pbc = [bool(value) for value in atoms.get_pbc()]
            except (AttributeError, TypeError, ValueError) as exc:
                raise ValueError(f"CORRUPT_INPUT: invalid extended-XYZ PBC metadata at frame {frame_index}") from exc
            if len(embedded_pbc) != 3:
                raise ValueError(f"CORRUPT_INPUT: extended-XYZ PBC must contain three flags at frame {frame_index}")
        yield {
            "frame_index": frame_index,
            "symbols": symbols,
            "cell_dimensions_angstrom": cell_dimensions,
            "pbc": embedded_pbc,
            field: values,
            "value_unit": value_unit,
            "value_source": field_source,
        }


def iter_cp2k_xyz_artifact_frames(
    project_root: str | Path,
    artifact_id: str,
    *,
    trajectory_role: str,
    value_unit: str,
) -> Iterator[dict[str, Any]]:
    """Resolve and stream a registered XYZ artifact; recheck its SHA after reading."""
    path = resolve_artifact_path(project_root, artifact_id)
    before = sha256_file(path)
    try:
        yield from iter_cp2k_xyz_frames(path, trajectory_role=trajectory_role, value_unit=value_unit)
    finally:
        after = sha256_file(path)
        if before != after:
            raise ValueError("ARTIFACT_CHANGED_DURING_READ: source SHA-256 changed during trajectory reading")


def md_reader_capabilities() -> dict[str, Any]:
    readers = list_md_readers()
    return {
        "readers": readers,
        "cp2k_energy_available": next(x["available"] for x in readers if x["reader_id"] == "chem-scitoolkit-cp2k-energy"),
        "xyz_streaming_available": next(x["available"] for x in readers if x["reader_id"] == "ase-xyz"),
        "mdanalysis_available": next(x["available"] for x in readers if x["reader_id"] == "MDAnalysis-xyz"),
        "chem_scitoolkit_source_sha": CHEM_SCI_TOOLKIT_SOURCE_SHA,
    }
