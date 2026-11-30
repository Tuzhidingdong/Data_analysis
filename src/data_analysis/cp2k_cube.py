"""ASE-backed Gaussian Cube volumetric reader and file-backed Artifact storage.

The Cube numeric payload is parsed by ASE's public ase.io.cube.read_cube API.
This module validates only the small format header needed for bounds, unit
convention and dataset routing; it does not implement a second data parser.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any, Mapping

from .artifact_store import (
    load_artifact_record,
    register_derived_artifact,
    resolve_artifact_path,
)
from .dft_provenance import create_dft_analysis_run, persist_dft_analysis_run

PARSER_ID = "ase.io.cube.read_cube"
PARSER_CONTRACT_VERSION = "1.0.0"
DEFAULT_MAX_FILE_BYTES = 256 * 1024 * 1024
DEFAULT_MAX_VOXELS = 5_000_000
MAX_HEADER_ATOMS = 1_000_000
MAX_DATASET_LABELS = 1024


@dataclass
class CubeReadError(ValueError):
    """A fail-closed Cube input or parser failure with an exact stage."""

    status: str
    stage: str
    message: str
    diagnostics: dict[str, Any]

    def __str__(self) -> str:
        return f"{self.stage}: {self.message}"


@dataclass
class CubeVolume:
    """In-memory parsed values plus compact, JSON-safe source metadata."""

    values: Any
    metadata: dict[str, Any]


def _sha256_and_nul_scan(path: Path, *, block_bytes: int = 1024 * 1024) -> tuple[str, int, list[int], int]:
    digest = hashlib.sha256()
    nul_count = 0
    nul_offsets: list[int] = []
    total = 0
    with path.open("rb") as stream:
        while True:
            block = stream.read(block_bytes)
            if not block:
                break
            digest.update(block)
            start = 0
            while True:
                offset = block.find(b"\x00", start)
                if offset < 0:
                    break
                nul_count += 1
                if len(nul_offsets) < 32:
                    nul_offsets.append(total + offset)
                start = offset + 1
            total += len(block)
    return digest.hexdigest(), total, nul_offsets, nul_count


def _float_fields(tokens: list[str], *, count: int, context: str) -> list[float]:
    if len(tokens) < count:
        raise CubeReadError(
            "corrupt_input", "header_validation",
            f"{context} requires at least {count} numeric fields",
            {"context": context, "observed_field_count": len(tokens)},
        )
    try:
        values = [float(item) for item in tokens[:count]]
    except ValueError as exc:
        raise CubeReadError(
            "corrupt_input", "header_validation",
            f"{context} contains a non-numeric field",
            {"context": context, "fields": tokens[:count]},
        ) from exc
    if not all(math.isfinite(value) for value in values):
        raise CubeReadError(
            "corrupt_input", "header_validation",
            f"{context} contains a non-finite field",
            {"context": context, "fields": tokens[:count]},
        )
    return values


def _line_tokens(line: str, *, line_number: int, purpose: str) -> list[str]:
    tokens = line.split()
    if not tokens:
        raise CubeReadError(
            "corrupt_input", "header_validation",
            f"unexpected end of file while reading {purpose}",
            {"line_number": line_number, "purpose": purpose},
        )
    return tokens


def _axis_order(comment: str) -> list[int]:
    """Return data-axis order used by ASE when Cube loop annotations are present."""
    if "OUTER LOOP" not in comment.upper():
        return [0, 1, 2]
    matches = re.findall(
        r"(?:OUTER|MIDDLE|INNER)\s+LOOP\s*:\s*([XYZ])",
        comment,
        flags=re.IGNORECASE,
    )
    if len(matches) != 3 or {value.upper() for value in matches} != {"X", "Y", "Z"}:
        raise CubeReadError(
            "unsupported_format", "header_validation",
            "Cube loop-order comment is not a complete XYZ permutation",
            {"second_comment_line": comment.rstrip("\r\n")},
        )
    return ["XYZ".index(value.upper()) for value in matches]


def _read_header(
    path: Path,
    *,
    max_voxels: int,
) -> dict[str, Any]:
    """Read only the Cube header records; ASE remains responsible for field values."""
    header_lines: list[str] = []
    with path.open("r", encoding="utf-8", errors="strict", newline="") as stream:
        for line_number in range(1, 3):
            line = stream.readline()
            if not line:
                raise CubeReadError(
                    "corrupt_input", "header_validation",
                    "Cube file must contain two comment lines",
                    {"line_number": line_number},
                )
            header_lines.append(line)

        comment_lines = [header_lines[0].rstrip("\r\n"), header_lines[1].rstrip("\r\n")]
        line = stream.readline()
        if not line:
            raise CubeReadError(
                "corrupt_input", "header_validation",
                "Cube origin/atom-count record is missing",
                {"line_number": 3},
            )
        header_lines.append(line)
        origin_tokens = _line_tokens(line, line_number=3, purpose="origin record")
        if len(origin_tokens) not in {4, 5}:
            raise CubeReadError(
                "unsupported_format", "header_validation",
                "origin record must contain atom count, three origin values and optional NVAL",
                {"line_number": 3, "field_count": len(origin_tokens)},
            )
        try:
            signed_atom_count = int(origin_tokens[0])
        except ValueError as exc:
            raise CubeReadError(
                "corrupt_input", "header_validation",
                "atom count is not an integer",
                {"line_number": 3, "value": origin_tokens[0]},
            ) from exc
        atom_count = abs(signed_atom_count)
        if atom_count > MAX_HEADER_ATOMS:
            raise CubeReadError(
                "corrupt_input", "header_validation",
                f"atom count exceeds the configured limit ({MAX_HEADER_ATOMS})",
                {"atom_count": atom_count, "maximum": MAX_HEADER_ATOMS},
            )
        raw_origin = _float_fields(origin_tokens[1:4], count=3, context="Cube origin")
        try:
            value_count = int(origin_tokens[4]) if len(origin_tokens) == 5 else 1
        except ValueError as exc:
            raise CubeReadError(
                "corrupt_input", "header_validation",
                "NVAL field must be a positive integer",
                {"line_number": 3, "value": origin_tokens[4]},
            ) from exc
        if value_count < 1:
            raise CubeReadError(
                "corrupt_input", "header_validation",
                "NVAL field must be a positive integer",
                {"dataset_value_count": value_count},
            )

        grid_counts: list[int] = []
        raw_vectors: list[list[float]] = []
        for axis in range(3):
            line_number = 4 + axis
            line = stream.readline()
            if not line:
                raise CubeReadError(
                    "corrupt_input", "header_validation",
                    "Cube grid-vector record is missing",
                    {"line_number": line_number, "axis": axis},
                )
            header_lines.append(line)
            tokens = _line_tokens(line, line_number=line_number, purpose="grid-vector record")
            if len(tokens) != 4:
                raise CubeReadError(
                    "unsupported_format", "header_validation",
                    "each grid-vector record must contain a count and three vector components",
                    {"line_number": line_number, "field_count": len(tokens)},
                )
            try:
                raw_count = float(tokens[0])
                count = int(raw_count)
            except ValueError as exc:
                raise CubeReadError(
                    "corrupt_input", "header_validation",
                    "grid count is not numeric",
                    {"line_number": line_number, "value": tokens[0]},
                ) from exc
            if not math.isfinite(raw_count) or raw_count != count or count == 0:
                raise CubeReadError(
                    "corrupt_input", "header_validation",
                    "grid count must be a finite non-zero integer",
                    {"line_number": line_number, "value": tokens[0]},
                )
            vector = _float_fields(tokens[1:4], count=3, context=f"grid vector {axis}")
            if math.sqrt(sum(value * value for value in vector)) == 0:
                raise CubeReadError(
                    "corrupt_input", "header_validation",
                    "grid vector cannot be the zero vector",
                    {"line_number": line_number, "axis": axis},
                )
            grid_counts.append(count)
            raw_vectors.append(vector)

        signs = {1 if count > 0 else -1 for count in grid_counts}
        if len(signs) != 1:
            raise CubeReadError(
                "unsupported_format", "header_validation",
                "mixed positive/negative grid counts have an ambiguous coordinate convention",
                {"grid_counts_in_header": grid_counts},
            )
        positive_counts = [abs(count) for count in grid_counts]
        voxel_count = math.prod(positive_counts)
        if voxel_count > max_voxels:
            raise CubeReadError(
                "corrupt_input", "resource_limit",
                f"Cube voxel count {voxel_count} exceeds configured limit {max_voxels}",
                {"voxel_count": voxel_count, "maximum_voxels": max_voxels},
            )

        atom_records: list[dict[str, Any]] = []
        atom_line_start = len(header_lines)
        for atom_index in range(atom_count):
            line_number = 7 + atom_index
            line = stream.readline()
            if not line:
                raise CubeReadError(
                    "corrupt_input", "header_validation",
                    "Cube atom record is truncated",
                    {"line_number": line_number, "atom_index": atom_index},
                )
            header_lines.append(line)
            tokens = _line_tokens(line, line_number=line_number, purpose="atom record")
            if len(tokens) < 5:
                raise CubeReadError(
                    "corrupt_input", "header_validation",
                    "atom record must contain atomic number, charge and three coordinates",
                    {"line_number": line_number, "atom_index": atom_index, "field_count": len(tokens)},
                )
            try:
                atomic_number = int(tokens[0])
                charge = float(tokens[1])
            except ValueError as exc:
                raise CubeReadError(
                    "corrupt_input", "header_validation",
                    "atom atomic-number or charge field is invalid",
                    {"line_number": line_number, "atom_index": atom_index},
                ) from exc
            coordinates = _float_fields(tokens[2:5], count=3, context=f"atom {atom_index} coordinates")
            if atomic_number < 0 or not math.isfinite(charge):
                raise CubeReadError(
                    "corrupt_input", "header_validation",
                    "atom number must be non-negative and charge finite",
                    {"line_number": line_number, "atom_index": atom_index},
                )
            atom_records.append({
                "atomic_number": atomic_number,
                "charge": charge,
                "coordinates_in_source_units": coordinates,
                "extra_fields": tokens[5:],
            })
        atom_line_end = len(header_lines)

        dataset_labels: list[int] = []
        if signed_atom_count < 0:
            label_line = stream.readline()
            if not label_line:
                raise CubeReadError(
                    "corrupt_input", "header_validation",
                    "negative atom count declares dataset labels but label record is missing",
                    {"line_number": 7 + atom_count},
                )
            header_lines.append(label_line)
            tokens = _line_tokens(
                label_line, line_number=7 + atom_count, purpose="dataset-label count",
            )
            try:
                declared_label_count = int(tokens[0])
                dataset_labels.extend(int(item) for item in tokens[1:])
            except ValueError as exc:
                raise CubeReadError(
                    "corrupt_input", "header_validation",
                    "dataset label record contains a non-integer field",
                    {"line_number": 7 + atom_count},
                ) from exc
            if declared_label_count < 1 or declared_label_count > MAX_DATASET_LABELS:
                raise CubeReadError(
                    "unsupported_format", "header_validation",
                    "dataset-label count is outside the supported bound (must be at least one)",
                    {"declared_label_count": declared_label_count, "maximum": MAX_DATASET_LABELS},
                )
            while len(dataset_labels) < declared_label_count:
                next_line = stream.readline()
                if not next_line:
                    raise CubeReadError(
                        "corrupt_input", "header_validation",
                        "Cube dataset-label list is truncated",
                        {"declared_label_count": declared_label_count, "observed_labels": len(dataset_labels)},
                    )
                header_lines.append(next_line)
                try:
                    dataset_labels.extend(int(item) for item in next_line.split())
                except ValueError as exc:
                    raise CubeReadError(
                        "corrupt_input", "header_validation",
                        "Cube dataset-label list contains a non-integer field",
                        {"declared_label_count": declared_label_count},
                    ) from exc
            if len(dataset_labels) != declared_label_count:
                raise CubeReadError(
                    "corrupt_input", "header_validation",
                    "Cube dataset-label list contains more labels than declared",
                    {"declared_label_count": declared_label_count, "observed_labels": len(dataset_labels)},
                )


    axis_order = _axis_order(comment_lines[1])
    if value_count != 1 or len(dataset_labels) > 1:
        raise CubeReadError(
            "unsupported_format", "header_validation",
            "multiple scalar values/datasets per voxel are not supported; no field is silently selected",
            {"dataset_value_count": value_count, "dataset_labels": dataset_labels},
        )
    determinant = (
        raw_vectors[0][0] * (raw_vectors[1][1] * raw_vectors[2][2] - raw_vectors[1][2] * raw_vectors[2][1])
        - raw_vectors[0][1] * (raw_vectors[1][0] * raw_vectors[2][2] - raw_vectors[1][2] * raw_vectors[2][0])
        + raw_vectors[0][2] * (raw_vectors[1][0] * raw_vectors[2][1] - raw_vectors[1][1] * raw_vectors[2][0])
    )
    if not math.isfinite(determinant) or abs(determinant) < 1e-14:
        raise CubeReadError(
            "corrupt_input", "header_validation",
            "grid vectors are linearly dependent and do not define a 3D voxel basis",
            {"grid_vector_determinant": determinant},
        )

    castep_trim = "castep2cube" in comment_lines[1].lower()
    expected_counts = [count - 1 if castep_trim else count for count in positive_counts]
    if min(expected_counts) < 1:
        raise CubeReadError(
            "corrupt_input", "header_validation",
            "CASTEP duplicate-boundary convention leaves an empty grid axis",
            {"grid_counts_in_header": grid_counts},
        )

    return {
        "header_lines": header_lines,
        "atom_line_start": atom_line_start,
        "atom_line_end": atom_line_end,
        "comment_lines": comment_lines,
        "signed_atom_count": signed_atom_count,
        "atom_count": atom_count,
        "raw_origin": raw_origin,
        "grid_counts_in_header": grid_counts,
        "grid_counts": positive_counts,
        "raw_grid_vectors": raw_vectors,
        "dataset_value_count": value_count,
        "dataset_labels": dataset_labels,
        "axis_order": axis_order,
        "expected_shape": [expected_counts[index] for index in axis_order],
        "castep_boundary_trim": castep_trim,
        "atom_records": atom_records,
        "voxel_count_in_header": voxel_count,
    }


def _ase_reader() -> tuple[Any, float, str]:
    try:
        from ase.io.cube import read_cube
        from ase.units import Bohr
        try:
            version = importlib.metadata.version("ase")
        except importlib.metadata.PackageNotFoundError:
            import ase
            version = str(getattr(ase, "__version__", "unknown"))
    except (ImportError, ModuleNotFoundError) as exc:
        raise CubeReadError(
            "reader_unavailable", "ase_api_import",
            "ASE is optional; install the repository's materials extra to read Gaussian Cube files",
            {"required_api": "ase.io.cube.read_cube"},
        ) from exc
    if not callable(read_cube) or not math.isfinite(float(Bohr)) or float(Bohr) <= 0:
        raise CubeReadError(
            "reader_unavailable", "ase_api_check",
            "installed ASE does not expose a usable read_cube API and Bohr conversion constant",
            {"ase_version": version},
        )
    return read_cube, float(Bohr), version


def _normalized_cube_stream(
    path: Path,
    header: dict[str, Any],
    bohr: float,
    *,
    convert_angstrom_coordinates: bool,
):
    """Build a temporary ASE-readable stream for Cube files whose counts declare Å.

    ASE interprets header coordinates as Bohr and requires non-negative grid
    dimensions. The temporary header is normalized for ASE; explicit Angstrom
    coordinates are converted to Bohr for parsing. Source bytes are untouched.
    """
    temp = tempfile.TemporaryFile(mode="w+t", encoding="utf-8", newline="")
    lines = list(header["header_lines"])
    origin_tokens = lines[2].split()
    if convert_angstrom_coordinates:
        origin_tokens[1:4] = [format(float(value) / bohr, ".16g") for value in origin_tokens[1:4]]
    lines[2] = " ".join(origin_tokens) + "\n"
    for offset in range(3):
        line_index = 3 + offset
        tokens = lines[line_index].split()
        tokens[0] = str(abs(int(float(tokens[0]))))
        if convert_angstrom_coordinates:
            tokens[1:4] = [format(float(value) / bohr, ".16g") for value in tokens[1:4]]
        lines[line_index] = " ".join(tokens) + "\n"
    for line_index in range(header["atom_line_start"], header["atom_line_end"]):
        tokens = lines[line_index].split()
        if convert_angstrom_coordinates:
            tokens[2:5] = [format(float(value) / bohr, ".16g") for value in tokens[2:5]]
        lines[line_index] = " ".join(tokens) + "\n"
    try:
        with path.open("r", encoding="utf-8", errors="strict", newline="") as source:
            for _ in header["header_lines"]:
                if not source.readline():
                    raise CubeReadError(
                        "corrupt_input", "header_recheck",
                        "Cube source changed while preparing the ASE input stream",
                        {},
                    )
            temp.writelines(lines)
            shutil.copyfileobj(source, temp, length=1024 * 1024)
        temp.seek(0)
        return temp
    except Exception:
        temp.close()
        raise


def _composition(symbols: list[str]) -> dict[str, int]:
    result: dict[str, int] = {}
    for symbol in symbols:
        result[symbol] = result.get(symbol, 0) + 1
    return dict(sorted(result.items()))


def _compare_external_composition(
    parsed: dict[str, int], external: Mapping[str, Any] | None,
) -> tuple[bool | None, str | None]:
    if not isinstance(external, Mapping):
        return None, None
    candidate = external.get("composition")
    if not isinstance(candidate, Mapping):
        return None, None
    normalized: dict[str, int] = {}
    try:
        for symbol, count in candidate.items():
            if isinstance(count, bool):
                raise ValueError("boolean composition count")
            integer_count = int(count)
            if float(count) != integer_count or integer_count < 0:
                raise ValueError("non-integral or negative composition count")
            normalized[str(symbol)] = integer_count
    except (TypeError, ValueError, OverflowError):
        return None, "External composition metadata is present but is not a non-negative integer symbol-to-count mapping; no comparison was made."
    normalized = dict(sorted(normalized.items()))
    mismatch = normalized != parsed
    if mismatch:
        return True, (
            "Parsed Cube atom composition differs from external sample metadata; both records are retained separately."
        )
    return False, None


def parse_cube_file(
    path: str | Path,
    *,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_voxels: int = DEFAULT_MAX_VOXELS,
    coordinate_unit_override: str | None = None,
    field_role: str | None = None,
    field_name: str | None = None,
    field_unit: str | None = None,
    external_sample_metadata: Mapping[str, Any] | None = None,
) -> CubeVolume:
    """Parse one Cube field with ASE, retaining values and coordinate provenance.

    Positive counts use the standard Cube Bohr convention. Negative grid counts
    are ambiguous across writer variants and therefore require an explicit unit
    override. Header normalization for ASE happens only in a temporary stream.
    """
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise CubeReadError(
            "source_unavailable", "source_resolution",
            f"Cube source is not a regular file: {source}", {"source_path": str(source)},
        )
    if max_file_bytes < 1 or max_voxels < 1:
        raise ValueError("max_file_bytes and max_voxels must be positive")
    stat_before = source.stat()
    if stat_before.st_size > max_file_bytes:
        raise CubeReadError(
            "corrupt_input", "resource_limit",
            f"Cube file size {stat_before.st_size} exceeds configured limit {max_file_bytes}",
            {"size_bytes": stat_before.st_size, "maximum_file_bytes": max_file_bytes},
        )
    source_sha, source_size, nul_offsets, nul_count = _sha256_and_nul_scan(source)
    stat_after_scan = source.stat()
    if stat_before.st_size != stat_after_scan.st_size or stat_before.st_mtime_ns != stat_after_scan.st_mtime_ns:
        raise CubeReadError(
            "source_changed", "source_integrity_check",
            "Cube source changed during the read-only preflight scan",
            {"source_path": str(source)},
        )
    if nul_count:
        raise CubeReadError(
            "corrupt_input", "nul_byte_preflight",
            "Cube source contains NUL bytes; ASE parsing was not attempted and source bytes were not modified",
            {
                "nul_byte_count": nul_count,
                "first_nul_byte_offsets": nul_offsets,
                "source_size_bytes": source_size,
                "source_sha256": source_sha,
            },
        )

    try:
        header = _read_header(source, max_voxels=max_voxels)
    except UnicodeDecodeError as exc:
        raise CubeReadError(
            "corrupt_input", "header_encoding",
            f"Cube header is not valid UTF-8/ASCII text: {exc}",
            {"source_sha256": source_sha},
        ) from exc

    signs = {1 if count > 0 else -1 for count in header["grid_counts_in_header"]}
    if coordinate_unit_override is not None:
        selected_coordinate_unit = str(coordinate_unit_override).strip().lower()
        if selected_coordinate_unit not in {"bohr", "angstrom"}:
            raise ValueError("coordinate_unit_override must be bohr or angstrom")
        coordinate_unit_basis = "explicit_caller_override"
    elif next(iter(signs)) > 0:
        selected_coordinate_unit = "bohr"
        coordinate_unit_basis = "standard_cube_bohr_convention"
    else:
        raise CubeReadError(
            "unsupported_format", "coordinate_unit_resolution",
            "negative grid counts are not a reliable unit declaration across Cube writer variants; pass coordinate_unit_override=bohr or angstrom",
            {"grid_counts_in_header": header["grid_counts_in_header"], "coordinate_unit_override_required": True},
        )
    read_cube, bohr, ase_version = _ase_reader()
    try:
        normalize_counts = any(count < 0 for count in header["grid_counts_in_header"])
        if normalize_counts or selected_coordinate_unit == "angstrom":
            with _normalized_cube_stream(
                source, header, bohr,
                convert_angstrom_coordinates=(selected_coordinate_unit == "angstrom"),
            ) as stream:
                parsed = read_cube(
                    stream, read_data=True,
                    program="castep" if header["castep_boundary_trim"] else None,
                )
        else:
            with source.open("r", encoding="utf-8", errors="strict", newline="") as stream:
                parsed = read_cube(
                    stream, read_data=True,
                    program="castep" if header["castep_boundary_trim"] else None,
                )
    except CubeReadError:
        raise
    except Exception as exc:
        message = str(exc)
        truncated_hint = (
            "truncated_or_extra_voxel_values"
            if any(term in message.lower() for term in ("reshape", "cannot reshape", "size mismatch"))
            else "ase_cube_reader_rejected_input"
        )
        raise CubeReadError(
            "corrupt_input", "ase_read_cube",
            f"{type(exc).__name__}: {message}",
            {
                "ase_version": ase_version,
                "diagnostic": truncated_hint,
                "grid_counts_in_header": header["grid_counts_in_header"],
                "expected_data_shape": header["expected_shape"],
                "source_sha256": source_sha,
            },
        ) from exc

    if not isinstance(parsed, Mapping) or not {"atoms", "data", "origin", "spacing"}.issubset(parsed):
        raise CubeReadError(
            "reader_unavailable", "ase_api_contract",
            "ASE read_cube returned an unexpected payload; atoms/data/origin/spacing are required",
            {"ase_version": ase_version, "returned_keys": sorted(parsed) if isinstance(parsed, Mapping) else None},
        )
    try:
        import numpy as np
        values = np.asarray(parsed["data"])
        spacing = np.asarray(parsed["spacing"], dtype=float)
        origin = np.asarray(parsed["origin"], dtype=float)
        atoms = parsed["atoms"]
    except Exception as exc:
        raise CubeReadError(
            "corrupt_input", "ase_payload_validation",
            f"ASE payload cannot be converted to numeric arrays: {type(exc).__name__}: {exc}",
            {"ase_version": ase_version},
        ) from exc
    if values.ndim != 3 or list(values.shape) != header["expected_shape"]:
        raise CubeReadError(
            "corrupt_input", "ase_payload_validation",
            "ASE field shape does not match the Cube grid header and loop-order convention",
            {
                "observed_shape": list(values.shape),
                "expected_shape": header["expected_shape"],
                "grid_counts_in_header": header["grid_counts_in_header"],
                "data_axis_order": header["axis_order"],
                "castep_boundary_trim": header["castep_boundary_trim"],
            },
        )
    if spacing.shape != (3, 3) or origin.shape != (3,):
        raise CubeReadError(
            "reader_unavailable", "ase_payload_validation",
            "ASE origin/spacing dimensions do not match the Cube contract",
            {"origin_shape": list(origin.shape), "spacing_shape": list(spacing.shape)},
        )
    if not np.isfinite(spacing).all() or not np.isfinite(origin).all():
        raise CubeReadError(
            "corrupt_input", "ase_payload_validation",
            "ASE origin or voxel vectors contain non-finite values",
            {},
        )
    nonfinite_mask = ~np.isfinite(values)
    nonfinite_count = int(nonfinite_mask.sum())
    if nonfinite_count:
        first_bad = np.argwhere(nonfinite_mask)[:16].tolist()
        raise CubeReadError(
            "corrupt_input", "field_validation",
            "Cube field contains non-finite voxel values",
            {"nonfinite_value_count": nonfinite_count, "first_nonfinite_indices": first_bad},
        )
    if int(values.size) != math.prod(header["expected_shape"]):
        raise CubeReadError(
            "corrupt_input", "field_validation",
            "Cube field value count does not match the expected grid size",
            {"observed_voxel_count": int(values.size), "expected_shape": header["expected_shape"]},
        )

    axis_order = header["axis_order"]
    voxel_vectors = spacing[axis_order]
    try:
        symbols = list(atoms.get_chemical_symbols())
        atomic_numbers = [int(value) for value in atoms.get_atomic_numbers()]
        atom_positions = np.asarray(atoms.get_positions(), dtype=float)
        atom_cell = np.asarray(atoms.cell, dtype=float)
    except Exception as exc:
        raise CubeReadError(
            "reader_unavailable", "ase_atom_payload",
            f"ASE Atoms object is missing expected geometry APIs: {type(exc).__name__}: {exc}",
            {"ase_version": ase_version},
        ) from exc
    if atom_positions.shape != (header["atom_count"], 3) or not np.isfinite(atom_positions).all():
        raise CubeReadError(
            "corrupt_input", "ase_atom_payload",
            "ASE atom coordinates do not match the Cube atom count or contain non-finite values",
            {"atom_count": header["atom_count"], "positions_shape": list(atom_positions.shape)},
        )
    if not np.isfinite(atom_cell).all():
        raise CubeReadError(
            "corrupt_input", "ase_atom_payload",
            "ASE atom-cell geometry contains non-finite values",
            {},
        )

    composition = _composition(symbols)
    external = dict(external_sample_metadata or {})
    try:
        json.dumps(external, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("external_sample_metadata must be finite JSON-compatible metadata") from exc
    mismatch, mismatch_warning = _compare_external_composition(composition, external)
    warnings = [
        "Cube syntax does not identify whether the scalar field is electron density, electrostatic potential or another quantity."
    ]
    if any(count < 0 for count in header["grid_counts_in_header"]):
        warnings.append("Negative grid-count signs were preserved; coordinate units were supplied explicitly because Cube writer conventions differ.")
    if header["castep_boundary_trim"]:
        warnings.append("ASE applied the CASTEP duplicate-boundary convention and removed the final voxel along each grid axis.")
    if mismatch_warning:
        warnings.append(mismatch_warning)

    import numpy as np
    source_sha_after, source_size_after, _, _ = _sha256_and_nul_scan(source)
    stat_after_parse = source.stat()
    if (
        source_sha_after != source_sha
        or source_size_after != source_size
        or stat_before.st_size != stat_after_parse.st_size
        or stat_before.st_mtime_ns != stat_after_parse.st_mtime_ns
    ):
        raise CubeReadError(
            "source_changed", "source_integrity_check",
            "Cube source changed while ASE was parsing it; parsed output was discarded",
            {"source_sha256_before": source_sha, "source_sha256_after": source_sha_after},
        )

    field_role_value = str(field_role).strip() if field_role else "unknown"
    field_name_value = str(field_name).strip() if field_name else "unknown"
    field_unit_value = str(field_unit).strip() if field_unit else "unknown"
    metadata = {
        "schema_version": "1.0.0",
        "dataset_type": "volumetric_field",
        "source_path": str(source),
        "source_size_bytes": source_size,
        "source_sha256": source_sha,
        "parser": {
            "id": PARSER_ID,
            "contract_version": PARSER_CONTRACT_VERSION,
            "software": "ASE",
            "software_version": ase_version,
            "numpy_version": str(np.__version__),
            "bohr_angstrom": bohr,
        },
        "field": {
            "role": field_role_value,
            "name": field_name_value,
            "unit": field_unit_value,
            "identity_basis": "explicit_caller_metadata" if any((field_role, field_name, field_unit)) else "unknown",
        },
        "shape": [int(value) for value in values.shape],
        "voxel_count": int(values.size),
        "finite_value_count": int(values.size),
        "dtype": str(values.dtype),
        "origin_angstrom": [float(value) for value in origin],
        "voxel_vectors_angstrom": [[float(value) for value in row] for row in voxel_vectors],
        "ase_spacing_angstrom_in_header_axis_order": [[float(value) for value in row] for row in spacing],
        "atom_count": header["atom_count"],
        "atom_records": header["atom_records"],
        "atom_atomic_numbers": atomic_numbers,
        "atom_chemical_symbols": symbols,
        "atom_positions_angstrom": [[float(value) for value in row] for row in atom_positions],
        "atom_cell_angstrom_in_header_axis_order": [[float(value) for value in row] for row in atom_cell],
        "parsed_composition": composition,
        "external_sample_metadata": external,
        "external_composition_mismatch": mismatch,
        "grid_counts_in_header": header["grid_counts_in_header"],
        "grid_counts_absolute": header["grid_counts"],
        "source_coordinate_unit": selected_coordinate_unit,
        "normalized_coordinate_unit": "angstrom",
        "coordinate_unit_basis": coordinate_unit_basis,
        "raw_origin_in_source_units": header["raw_origin"],
        "raw_grid_vectors_in_source_units": header["raw_grid_vectors"],
        "data_axis_order": ["X", "Y", "Z"],
        "source_loop_order": ["XYZ"[index] for index in axis_order],
        "dataset_value_count": header["dataset_value_count"],
        "dataset_labels": header["dataset_labels"],
        "castep_boundary_trim": header["castep_boundary_trim"],
        "warnings": warnings,
        "limitations": [
            "Scalar-field identity and physical units are unknown unless explicitly supplied by caller metadata.",
            "Multi-dataset Cube files are rejected rather than selecting one dataset silently.",
            "Parsed composition is kept separate from external sample metadata; a mismatch is a warning, not an automatic sample reassignment.",
            "Successful parsing is structural only and does not imply scientific quality or validity.",
        ],
    }
    return CubeVolume(values=values, metadata=metadata)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json_new(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp-" + os.urandom(4).hex())
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            stream.write("\n")
        if path.exists():
            raise FileExistsError(f"refusing to overwrite Cube output: {path}")
        temporary.replace(path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def persist_cube_volume(
    volume: CubeVolume,
    output_dir: str | Path,
    *,
    project_root: str | Path | None = None,
    source_artifact_id: str | None = None,
) -> dict[str, Any]:
    """Persist values as NPY plus compact metadata; optionally register both Artifacts."""
    import numpy as np
    root = Path(project_root).expanduser().resolve() if project_root is not None else None
    if root is not None and not source_artifact_id:
        raise ValueError("source_artifact_id is required when registering Cube-derived Artifacts")
    target_dir = Path(output_dir).expanduser().resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    if root is not None:
        derived_root = (root / "data" / "derived").resolve()
        try:
            target_dir.relative_to(derived_root)
        except ValueError as exc:
            raise ValueError("Cube outputs must be stored beneath project data/derived") from exc

    source_sha = str(volume.metadata["source_sha256"])
    stem = f"{Path(volume.metadata['source_path']).stem}-{source_sha[:12]}"
    values_path = target_dir / f"{stem}.values.npy"
    metadata_path = target_dir / f"{stem}.metadata.json"
    if values_path.exists() or metadata_path.exists():
        raise FileExistsError(f"Cube derived output already exists for source {source_sha}")
    temporary_values = values_path.with_name(values_path.name + ".tmp-" + os.urandom(4).hex())
    with temporary_values.open("xb") as stream:
        np.save(stream, volume.values, allow_pickle=False)
    if values_path.exists():
        temporary_values.unlink(missing_ok=True)
        raise FileExistsError(values_path)
    temporary_values.replace(values_path)
    values_sha = _file_sha256(values_path)

    metadata = dict(volume.metadata)
    try:
        relative_values = values_path.relative_to(root).as_posix() if root is not None else str(values_path)
    except ValueError as exc:
        raise ValueError("Cube value file must be inside the project root") from exc
    metadata["storage"] = {
        "format": "NumPy NPY",
        "path": relative_values,
        "sha256": values_sha,
        "size_bytes": values_path.stat().st_size,
        "dtype": str(np.asarray(volume.values).dtype),
        "shape": [int(value) for value in np.asarray(volume.values).shape],
        "memory_mappable": True,
    }
    artifacts: dict[str, Any] = {}
    analysis_run_path = None
    if root is not None:
        binary_artifact = register_derived_artifact(
            root, values_path,
            source_artifact_ids=[str(source_artifact_id)],
            format_id="dft_cube_volume_npy",
            parser_id=PARSER_ID,
            parser_version=str(metadata["parser"]["software_version"]),
            provenance={
                "operation_id": "dft.cube.read",
                "source_sha256": source_sha,
                "volume_shape": metadata["shape"],
                "voxel_vectors_angstrom": metadata["voxel_vectors_angstrom"],
                "coordinate_units": "angstrom",
            },
            parse_status="parsed",
            parse_assurance="structurally_validated",
            quality_status="not_assessed",
            warnings=metadata["warnings"],
            limitations=metadata["limitations"],
        )
        metadata["volume_artifact_id"] = binary_artifact["artifact_id"]
        metadata["volume_artifact_sha256"] = binary_artifact["sha256"]
        metadata["storage"]["volume_artifact_id"] = binary_artifact["artifact_id"]
        metadata["storage"]["volume_artifact_sha256"] = binary_artifact["sha256"]
        _write_json_new(metadata_path, metadata)
        metadata_artifact = register_derived_artifact(
            root, metadata_path,
            source_artifact_ids=[str(source_artifact_id), binary_artifact["artifact_id"]],
            format_id="dft_cube_volume_metadata",
            parser_id=PARSER_ID,
            parser_version=str(metadata["parser"]["software_version"]),
            provenance={
                "operation_id": "dft.cube.read",
                "volume_artifact_id": binary_artifact["artifact_id"],
                "source_sha256": source_sha,
            },
            parse_status="parsed",
            parse_assurance="structurally_validated",
            quality_status="not_assessed",
            warnings=metadata["warnings"],
            limitations=metadata["limitations"],
        )
        source_record = load_artifact_record(root, str(source_artifact_id))
        source_descriptor = {
            "artifact_id": str(source_artifact_id),
            "sha256": str(source_record["sha256"]),
            "role": source_record.get("format_id") or "input",
            "format_id": source_record.get("format_id"),
            "source_locator": {
                "stored_relative_path": source_record.get("stored_relative_path") or source_record.get("relative_path"),
                "original_name": source_record.get("original_name"),
            },
        }
        analysis_run = create_dft_analysis_run(
            operation_id="dft.cube.read",
            operation_version=PARSER_CONTRACT_VERSION,
            input_artifacts=[source_descriptor],
            output_artifacts=[binary_artifact, metadata_artifact],
            parameters={
                "max_file_bytes": DEFAULT_MAX_FILE_BYTES,
                "max_voxels": DEFAULT_MAX_VOXELS,
                "field": metadata["field"],
            },
            software={
                "ase": str(metadata["parser"]["software_version"]),
                "numpy": str(metadata["parser"]["numpy_version"]),
                "data_analysis": "0.3.0",
            },
            parser_id=PARSER_ID,
            parser_version=str(metadata["parser"]["software_version"]),
            units={"coordinates": "angstrom"},
            warnings=metadata["warnings"],
            assumptions=["Cube field role and unit are not inferred from the file syntax."],
            source_locators=[source_descriptor["source_locator"]],
            qc_status="not_assessed",
        )
        analysis_run_path = persist_dft_analysis_run(str(root), analysis_run)
        artifacts = {
            "volume": binary_artifact,
            "metadata": metadata_artifact,
        }
    else:
        _write_json_new(metadata_path, metadata)

    return {
        "status": "persisted",
        "values_path": str(values_path),
        "metadata_path": str(metadata_path),
        "values_sha256": values_sha,
        "metadata": metadata,
        "artifacts": artifacts,
        "analysis_run_path": analysis_run_path,
    }


def read_cube_artifact(
    project_root: str | Path,
    source_artifact_id: str,
    *,
    output_dir: str | Path | None = None,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_voxels: int = DEFAULT_MAX_VOXELS,
    coordinate_unit_override: str | None = None,
    field_role: str | None = None,
    field_name: str | None = None,
    field_unit: str | None = None,
    external_sample_metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Artifact-ID entry point: verify source, parse Cube, persist and register outputs."""
    root = Path(project_root).expanduser().resolve()
    try:
        source_path = resolve_artifact_path(root, source_artifact_id)
        volume = parse_cube_file(
            source_path,
            max_file_bytes=max_file_bytes,
            max_voxels=max_voxels,
            coordinate_unit_override=coordinate_unit_override,
            field_role=field_role,
            field_name=field_name,
            field_unit=field_unit,
            external_sample_metadata=external_sample_metadata,
        )
        destination = (
            Path(output_dir) if output_dir is not None
            else root / "data" / "derived" / "cube_volumes"
        )
        persisted = persist_cube_volume(
            volume, destination, project_root=root, source_artifact_id=source_artifact_id,
        )
        return {
            "status": "parsed",
            "reader_id": PARSER_ID,
            "reader_version": volume.metadata["parser"]["software_version"],
            "source_artifact_id": source_artifact_id,
            "source_sha256": volume.metadata["source_sha256"],
            "data": {
                "shape": volume.metadata["shape"],
                "voxel_count": volume.metadata["voxel_count"],
                "origin_angstrom": volume.metadata["origin_angstrom"],
                "voxel_vectors_angstrom": volume.metadata["voxel_vectors_angstrom"],
                "parsed_composition": volume.metadata["parsed_composition"],
                "field": volume.metadata["field"],
                "storage": persisted["metadata"]["storage"],
                "volume_artifact_id": persisted["artifacts"]["volume"]["artifact_id"],
                "metadata_artifact_id": persisted["artifacts"]["metadata"]["artifact_id"],
            },
            "warnings": volume.metadata["warnings"],
            "analysis_run_path": persisted["analysis_run_path"],
        }
    except CubeReadError as exc:
        return {
            "status": exc.status,
            "source_artifact_id": source_artifact_id,
            "failure_stage": exc.stage,
            "error": exc.message,
            "diagnostics": exc.diagnostics,
            "data": None,
            "warnings": [],
        }
