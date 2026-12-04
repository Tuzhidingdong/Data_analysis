"""CP2K MD metadata resolution from explicitly associated, registered Job Artifacts.

This module never searches a project directory or correlates files by name. The
caller supplies the Job Record's Artifact descriptors; each path is resolved and
SHA-256 checked by the existing Artifact Store before a reader opens it.
"""
from __future__ import annotations

import math
import re
import shlex
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence
from .artifact_store import load_artifact_record, resolve_artifact_path
from .inventory import sha256_file

PARSER_ID = "data_analysis.cp2k_md_metadata"
PARSER_VERSION = "1.0.0"
CELL_ATOL_ANGSTROM = 1.0e-5
CELL_RTOL = 1.0e-6
TIMESTEP_ATOL_FS = 1.0e-6
TIMESTEP_RTOL = 1.0e-6

_ELEMENTS = set(
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn "
    "Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce "
    "Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At "
    "Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn "
    "Nh Fl Mc Lv Ts Og".split()
)
_LENGTH_FACTORS = {
    "ANGSTROM": 1.0, "ANGSTROMS": 1.0, "A": 1.0, "Å": 1.0,
    "BOHR": 0.529177210903, "A.U.": 0.529177210903, "AU": 0.529177210903,
    "NM": 10.0,
}
_TIME_FACTORS_FS = {"FS": 1.0, "FEMTOSECOND": 1.0, "FEMTOSECONDS": 1.0, "PS": 1000.0}


class CP2KMetadataError(ValueError):
    """A typed, fail-closed error from the CP2K Job metadata resolver."""

    def __init__(self, code: str, message: str, *, details: Mapping[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})


def _without_comment(line: str) -> str:
    quote = None
    for index, char in enumerate(line):
        if quote:
            if char == quote and (index == 0 or line[index - 1] != "\\"):
                quote = None
        elif char in {"'", '"'}:
            quote = char
        elif char in {"!", "#"}:
            return line[:index]
    return line


def _tokens(line: str) -> list[str]:
    try:
        return shlex.split(_without_comment(line), comments=False, posix=True)
    except ValueError:
        return _without_comment(line).split()


def _float(value: str, *, field: str, source: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise CP2KMetadataError(
            "CP2K_FIELD_UNSUPPORTED",
            f"{source}: {field} contains a non-numeric expression {value!r}; expressions are not evaluated",
        ) from exc
    if not math.isfinite(result):
        raise CP2KMetadataError("CP2K_FIELD_INVALID", f"{source}: {field} must be finite")
    return result


def _unit_and_values(values: Sequence[str], default_unit: str) -> tuple[str, list[str]]:
    selected = default_unit
    remaining = list(values)
    if remaining and remaining[0].startswith("[") and remaining[0].endswith("]"):
        selected = remaining.pop(0)[1:-1]
    elif remaining and remaining[-1].startswith("[") and remaining[-1].endswith("]"):
        selected = remaining.pop()[1:-1]
    return selected.upper(), remaining


def _length_factor(unit: str, *, source: str, field: str) -> float:
    factor = _LENGTH_FACTORS.get(unit.upper())
    if factor is None:
        raise CP2KMetadataError(
            "CP2K_UNIT_UNSUPPORTED",
            f"{source}: unsupported CP2K length unit {unit!r} for {field}",
        )
    return factor


def _time_factor_fs(unit: str, *, source: str) -> float:
    factor = _TIME_FACTORS_FS.get(unit.upper())
    if factor is None:
        raise CP2KMetadataError(
            "CP2K_UNIT_UNSUPPORTED",
            f"{source}: unsupported CP2K time unit {unit!r} for TIMESTEP",
        )
    return factor


def _angle_factor_degrees(unit: str, *, source: str) -> float:
    normalized = unit.upper()
    if normalized in {"DEG", "DEGREE", "DEGREES"}:
        return 1.0
    if normalized in {"RAD", "RADIAN", "RADIANS"}:
        return 180.0 / math.pi
    raise CP2KMetadataError(
        "CP2K_UNIT_UNSUPPORTED",
        f"{source}: unsupported angle unit {unit!r} for CELL/ALPHA_BETA_GAMMA",
    )


def _pbc(periodic: str) -> list[bool]:
    mapping = {
        "X": [True, False, False], "Y": [False, True, False],
        "Z": [False, False, True], "XY": [True, True, False],
        "XZ": [True, False, True], "YZ": [False, True, True],
        "XYZ": [True, True, True], "NONE": [False, False, False],
    }
    value = periodic.upper()
    if value not in mapping:
        raise CP2KMetadataError("CP2K_PBC_UNSUPPORTED", f"unsupported CP2K PERIODIC value: {periodic!r}")
    return mapping[value]


def _cell_dimensions_from_matrix(matrix: Sequence[Sequence[float]]) -> list[float]:
    if len(matrix) != 3 or any(len(row) != 3 for row in matrix):
        raise CP2KMetadataError("CP2K_CELL_INVALID", "cell vectors must form a 3x3 matrix")
    vectors = [[float(value) for value in row] for row in matrix]
    lengths = [math.sqrt(sum(value * value for value in vector)) for vector in vectors]
    if any(not math.isfinite(value) or value <= 1.0e-12 for value in lengths):
        raise CP2KMetadataError("CP2K_CELL_INVALID", "cell vectors must have finite positive lengths")

    def angle(left: Sequence[float], right: Sequence[float]) -> float:
        cosine = sum(a * b for a, b in zip(left, right)) / (
            math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
        )
        return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))

    return lengths + [angle(vectors[1], vectors[2]), angle(vectors[0], vectors[2]), angle(vectors[0], vectors[1])]


def _matrix_from_dimensions(dimensions: Sequence[float]) -> list[list[float]]:
    a, b, c, alpha, beta, gamma = [float(value) for value in dimensions]
    ar, br, gr = [math.radians(value) for value in (alpha, beta, gamma)]
    sin_gamma = math.sin(gr)
    if abs(sin_gamma) < 1.0e-12:
        raise CP2KMetadataError("CP2K_CELL_INVALID", "cell gamma angle is singular")
    cx = c * math.cos(br)
    cy = c * (math.cos(ar) - math.cos(br) * math.cos(gr)) / sin_gamma
    cz_sq = c * c - cx * cx - cy * cy
    if cz_sq <= 0:
        raise CP2KMetadataError("CP2K_CELL_INVALID", "cell angles do not define a positive volume")
    return [
        [a, 0.0, 0.0],
        [b * math.cos(gr), b * sin_gamma, 0.0],
        [cx, cy, math.sqrt(cz_sq)],
    ]


def _cells_match(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    left_matrix = left.get("vectors_angstrom") or _matrix_from_dimensions(left["dimensions_angstrom"])
    right_matrix = right.get("vectors_angstrom") or _matrix_from_dimensions(right["dimensions_angstrom"])
    return _matrix_close(left_matrix, right_matrix)


def _matrix_close(left: Sequence[Sequence[float]], right: Sequence[Sequence[float]]) -> bool:
    return all(
        math.isclose(float(left[i][j]), float(right[i][j]), rel_tol=CELL_RTOL, abs_tol=CELL_ATOL_ANGSTROM)
        for i in range(3) for j in range(3)
    )


def _parse_cp2k_text(path: Path, *, source_kind: str) -> dict[str, Any]:
    """Stream CP2K input/restart text and retain only the MD/cell/atom fields."""
    stack: list[tuple[str, str | None]] = []
    result: dict[str, Any] = {
        "source_kind": source_kind,
        "run_type": None,
        "timestep_fs": None,
        "timestep_status": "unavailable",
        "ensemble": None,
        "cell": None,
        "periodic": None,
        "periodic_status": "unavailable",
        "trajectory_section": False,
        "trajectory_format": None,
        "trajectory_format_status": "unavailable",
        "trajectory_unit": None,
        "trajectory_unit_status": "unavailable",
        "trajectory_stride": None,
        "trajectory_stride_status": "unavailable",
        "coordinate_labels": [],
        "kind_elements": {},
        "cell_file_name": None,
    }
    cell_data: dict[str, Any] = {
        "vectors": {}, "abc": None, "angles": [90.0, 90.0, 90.0],
        "unit": "ANGSTROM", "periodic": None, "unit_status": "defaulted",
        "angles_status": "defaulted", "periodic_status": "defaulted",
    }
    cell_seen = False
    trajectory_seen = False
    timestep_seen = False
    ensemble_seen = False
    trajectory_stride_seen = False

    with path.open("r", encoding="utf-8", errors="replace") as stream:
        for raw_line in stream:
            tokens = _tokens(raw_line)
            if not tokens:
                continue
            first = tokens[0]
            if first.startswith("&"):
                section = first[1:].upper()
                if section == "END":
                    if stack:
                        stack.pop()
                    continue
                if section == "TRAJECTORY" and "MOTION" in [name for name, _ in stack] and "PRINT" in [name for name, _ in stack]:
                    trajectory_seen = True
                parameter = " ".join(tokens[1:]).strip() or None
                stack.append((section, parameter))
                continue

            path_parts = [name for name, _ in stack]
            key = first.upper()
            values = tokens[1:]
            if key == "RUN_TYPE" and "GLOBAL" in path_parts and values:
                result["run_type"] = values[0].upper()
            if key == "TIMESTEP" and path_parts[-2:] == ["MOTION", "MD"] and values:
                unit, numeric = _unit_and_values(values, "FS")
                if len(numeric) != 1:
                    raise CP2KMetadataError("CP2K_FIELD_INVALID", f"{path}: MOTION/MD/TIMESTEP expects one value")
                result["timestep_fs"] = _float(numeric[0], field="TIMESTEP", source=str(path)) * _time_factor_fs(unit, source=str(path))
                result["timestep_status"] = "extracted"
                timestep_seen = True
            if key == "ENSEMBLE" and path_parts[-2:] == ["MOTION", "MD"] and values:
                result["ensemble"] = values[0].upper()
                ensemble_seen = True

            if "CELL" in path_parts and (
                "SUBSYS" in path_parts or source_kind == "restart" or path_parts[-1:] == ["CELL"]
            ):
                cell_seen = True
                if key == "UNIT" and values:
                    if len(values) != 1:
                        raise CP2KMetadataError("CP2K_FIELD_INVALID", f"{path}: CELL/UNIT accepts one unit")
                    cell_data["unit"] = values[0].strip("[]").upper()
                    cell_data["unit_status"] = "extracted"
                elif key == "PERIODIC" and values:
                    cell_data["periodic"] = values[0].upper()
                    cell_data["periodic_status"] = "extracted"
                elif key in {"A", "B", "C"}:
                    if any(value.startswith("[") and value.endswith("]") for value in values):
                        cell_data["unit_status"] = "extracted"
                    unit, numeric = _unit_and_values(values, cell_data["unit"])
                    if len(numeric) != 3:
                        raise CP2KMetadataError("CP2K_CELL_INVALID", f"{path}: CELL/{key} requires three numeric components")
                    factor = _length_factor(unit, source=str(path), field=f"CELL/{key}")
                    cell_data["vectors"][key] = [_float(x, field=f"CELL/{key}", source=str(path)) * factor for x in numeric]
                elif key == "ABC":
                    if any(value.startswith("[") and value.endswith("]") for value in values):
                        cell_data["unit_status"] = "extracted"
                    unit, numeric = _unit_and_values(values, cell_data["unit"])
                    if len(numeric) != 3:
                        raise CP2KMetadataError("CP2K_CELL_INVALID", f"{path}: CELL/ABC requires three lengths")
                    factor = _length_factor(unit, source=str(path), field="CELL/ABC")
                    cell_data["abc"] = [_float(x, field="CELL/ABC", source=str(path)) * factor for x in numeric]
                elif key == "ALPHA_BETA_GAMMA":
                    angle_unit, numeric = _unit_and_values(values, "DEG")
                    if len(numeric) != 3:
                        raise CP2KMetadataError("CP2K_CELL_INVALID", f"{path}: ALPHA_BETA_GAMMA requires three angles")
                    factor = _angle_factor_degrees(angle_unit, source=str(path))
                    cell_data["angles"] = [
                        _float(x, field=key, source=str(path)) * factor for x in numeric
                    ]
                    cell_data["angles_status"] = "extracted"
                elif key == "CELL_FILE_NAME" and values:
                    result["cell_file_name"] = values[0]

            if "TRAJECTORY" in path_parts and "PRINT" in path_parts and "MOTION" in path_parts:
                trajectory_seen = True
                if key == "UNIT" and values:
                    if len(values) != 1:
                        raise CP2KMetadataError("CP2K_FIELD_INVALID", f"{path}: TRAJECTORY/UNIT accepts one unit")
                    result["trajectory_unit"] = values[0].strip("[]").upper()
                    result["trajectory_unit_status"] = "extracted"
                elif key == "FORMAT" and values:
                    result["trajectory_format"] = values[0].upper()
                    result["trajectory_format_status"] = "extracted"
                elif key == "MD" and path_parts[-1:] == ["EACH"] and values:
                    try:
                        stride = int(values[0])
                    except ValueError as exc:
                        raise CP2KMetadataError("CP2K_FIELD_INVALID", f"{path}: TRAJECTORY/EACH/MD must be an integer") from exc
                    if stride <= 0:
                        raise CP2KMetadataError("CP2K_TRAJECTORY_STRIDE_INVALID", f"{path}: TRAJECTORY/EACH/MD must be positive")
                    result["trajectory_stride"] = stride
                    trajectory_stride_seen = True

            if "COORD" in path_parts and len(values) >= 3:
                # CP2K permits arithmetic expressions in COORD. Element/Kind
                # labels remain usable for topology even when coordinates do
                # not need (and must not be) evaluated by this metadata parser.
                result["coordinate_labels"].append(first)
            if path_parts[-1:] == ["KIND"] and stack[-1][1] and key == "ELEMENT" and values:
                result["kind_elements"][stack[-1][1].split()[0]] = values[0]

    if source_kind == "input":
        result["trajectory_section"] = trajectory_seen
        if trajectory_seen:
            if result["trajectory_format"] is None:
                result["trajectory_format"] = "XMOL"
                result["trajectory_format_status"] = "defaulted"
            if result["trajectory_unit"] is None:
                result["trajectory_unit"] = "ANGSTROM"
                result["trajectory_unit_status"] = "defaulted"
            if not trajectory_stride_seen:
                result["trajectory_stride"] = 1
                result["trajectory_stride_status"] = "defaulted"
            else:
                result["trajectory_stride_status"] = "extracted"
        result["trajectory_labels_available"] = result.get("trajectory_format") not in {
            "ATOMIC", "DCD", "DCD_ALIGNED_CELL",
        }
        if not timestep_seen:
            result["timestep_fs"] = 0.5
            result["timestep_status"] = "defaulted"
        if not ensemble_seen:
            result["ensemble"] = "NVE"
            result["ensemble_status"] = "defaulted"
        else:
            result["ensemble_status"] = "extracted"

    if cell_seen:
        if cell_data["periodic"] is None and source_kind == "input":
            cell_data["periodic"] = "XYZ"
            cell_data["periodic_status"] = "defaulted"
        result["periodic"] = cell_data["periodic"]
        result["periodic_status"] = cell_data["periodic_status"]
        if result.get("cell_file_name"):
            result["cell_unavailable_reason"] = (
                "CELL_FILE_NAME has precedence over inline CELL vectors; external cell Artifact parsing is not implemented"
            )
        elif cell_data["abc"] is not None and cell_data["vectors"]:
            raise CP2KMetadataError(
                "CP2K_CELL_SPECIFICATION_AMBIGUOUS",
                f"{path}: both CELL/ABC and one or more CELL/A|B|C vectors are supplied; CP2K 2025.2 metadata does not provide a safe precedence rule for this mixed declaration",
                details={
                    "field": "cell",
                    "abc": cell_data["abc"],
                    "vectors": cell_data["vectors"],
                },
            )
        elif cell_data["abc"] is not None:
            dimensions = list(cell_data["abc"]) + list(cell_data["angles"])
            _matrix_from_dimensions(dimensions)
            result["cell"] = {
                "dimensions_angstrom": dimensions,
                "source_kind": source_kind,
                "unit_status": cell_data["unit_status"],
                "angles_status": cell_data["angles_status"],
            }
        elif len(cell_data["vectors"]) == 3:
            vectors = [cell_data["vectors"][key] for key in ("A", "B", "C")]
            result["cell"] = {
                "vectors_angstrom": vectors,
                "dimensions_angstrom": _cell_dimensions_from_matrix(vectors),
                "source_kind": source_kind,
                "unit_status": cell_data["unit_status"],
                "angles_status": cell_data["angles_status"],
            }
    return result


def _scan_cp2k_output(path: Path) -> dict[str, Any]:
    """Stream a CP2K .out file; do not materialize the complete output in memory."""
    result: dict[str, Any] = {
        "run_type": None, "timestep_fs": None, "ensemble": None,
        "periodic": None, "cell": None, "cell_constant": True,
        "program_status": "unknown_or_incomplete", "recognized_lines": 0,
        "atoms": None,
    }
    current_vectors: dict[str, list[float]] = {}
    first_complete_cell = None
    latest_complete_cell = None
    coordinate_header_pending = False
    coordinate_table_active = False
    coordinate_table_finished = False
    coordinate_unit = None
    output_atoms: list[str] = []
    vector_pattern = re.compile(
        r"CELL\|\s*Vector\s+([ABC])\s*\[([^\]]+)\]\s*:\s*"
        r"([-+0-9.Ee]+)\s+([-+0-9.Ee]+)\s+([-+0-9.Ee]+)",
        re.IGNORECASE,
    )
    timestep_pattern = re.compile(
        r"MD\|\s*(?:Time\s*step|Timestep)\s*(?:\[([^\]]+)\])?\s*[:=]?\s*([-+0-9.Ee]+)",
        re.IGNORECASE,
    )
    with path.open("r", encoding="utf-8", errors="replace") as stream:
        for line in stream:
            coordinate_marker = re.search(r"ATOMIC\s+COORDINATES\s+IN\s+([A-Z0-9_.]+)", line, re.IGNORECASE)
            if coordinate_marker and not coordinate_table_finished and not output_atoms:
                coordinate_unit = coordinate_marker.group(1).upper()
                # Only element identity/order is needed; output coordinates are
                # not used by the RDF/MSD metadata resolver.
                coordinate_header_pending = True
            if coordinate_header_pending and re.search(r"\bAtom\s+Kind\s+Element\b", line, re.IGNORECASE):
                coordinate_header_pending = False
                coordinate_table_active = True
                continue
            if coordinate_table_active:
                fields = line.split()
                if len(fields) >= 7 and fields[0].isdigit() and fields[1].isdigit():
                    element = fields[2]
                    if element not in _ELEMENTS:
                        raise CP2KMetadataError(
                            "CP2K_OUTPUT_ELEMENT_INVALID",
                            f"{path}: unsupported element in CP2K output coordinate table: {element!r}",
                        )
                    output_atoms.append(element)
                    continue
                if output_atoms:
                    coordinate_table_active = False
                    coordinate_table_finished = True
                    result["atoms"] = {
                        "atom_count": len(output_atoms),
                        "element_order": list(output_atoms),
                        "coordinate_unit": coordinate_unit,
                    }
            match = re.search(r"GLOBAL\|\s*Run\s+type\s+([A-Z_]+)", line, re.IGNORECASE)
            if match:
                result["run_type"] = match.group(1).upper()
                result["recognized_lines"] += 1
            match = timestep_pattern.search(line)
            if match:
                unit = (match.group(1) or "FS").upper()
                result["timestep_fs"] = float(match.group(2)) * _time_factor_fs(unit, source=str(path))
                result["recognized_lines"] += 1
            match = re.search(r"MD\|\s*Ensemble\s+([A-Z0-9_]+)", line, re.IGNORECASE)
            if match:
                result["ensemble"] = match.group(1).upper()
                result["recognized_lines"] += 1
            match = re.search(
                r"CELL\|\s*Periodicity\s*:?\s*(XYZ|XY|XZ|YZ|X|Y|Z|NONE)\b",
                line,
                re.IGNORECASE,
            )
            if match:
                result["periodic"] = match.group(1).upper()
                result["recognized_lines"] += 1
            match = vector_pattern.search(line)
            if match:
                factor = _length_factor(match.group(2), source=str(path), field="output cell")
                current_vectors[match.group(1).upper()] = [
                    float(match.group(index)) * factor for index in (3, 4, 5)
                ]
                if len(current_vectors) == 3:
                    candidate = [current_vectors[key] for key in ("A", "B", "C")]
                    if first_complete_cell is None:
                        first_complete_cell = candidate
                    elif not _matrix_close(first_complete_cell, candidate):
                        result["cell_constant"] = False
                    latest_complete_cell = candidate
                    current_vectors = {}
                    result["recognized_lines"] += 1
            upper = line.upper()
            if "PROGRAM ENDED AT" in upper:
                result["program_status"] = "completed"
            elif "ABORT" in upper or "PROGRAM STOPPED IN" in upper:
                result["program_status"] = "failed_or_interrupted"

    if coordinate_table_active and output_atoms:
        result["atoms"] = {
            "atom_count": len(output_atoms),
            "element_order": list(output_atoms),
            "coordinate_unit": coordinate_unit,
        }
    if latest_complete_cell is not None:
        result["cell"] = {
            "vectors_angstrom": latest_complete_cell,
            "dimensions_angstrom": _cell_dimensions_from_matrix(latest_complete_cell),
            "source_kind": "output",
            "unit_status": "extracted",
        }
    return result


def _comment_cell(comment: str) -> tuple[dict[str, Any] | None, list[bool] | None]:
    lattice_match = re.search(r'Lattice\s*=\s*"([^"]+)"', comment, re.IGNORECASE)
    pbc_match = re.search(r'pbc\s*=\s*"([^"]+)"', comment, re.IGNORECASE)
    cell = None
    pbc = None
    if lattice_match:
        values = lattice_match.group(1).split()
        if len(values) != 9:
            raise CP2KMetadataError("CP2K_XYZ_CELL_INVALID", "extended-XYZ Lattice must contain nine values")
        numbers = [_float(value, field="XYZ Lattice", source="trajectory") for value in values]
        matrix = [numbers[0:3], numbers[3:6], numbers[6:9]]
        cell = {
            "vectors_angstrom": matrix,
            "dimensions_angstrom": _cell_dimensions_from_matrix(matrix),
            "source_kind": "trajectory",
            "unit_status": "embedded",
        }
    if pbc_match:
        flags = pbc_match.group(1).split()
        if len(flags) != 3 or any(flag.upper() not in {"T", "F", "TRUE", "FALSE"} for flag in flags):
            raise CP2KMetadataError("CP2K_XYZ_PBC_INVALID", "extended-XYZ pbc must contain three boolean flags")
        pbc = [flag.upper() in {"T", "TRUE"} for flag in flags]
    return cell, pbc


def _scan_xyz(path: Path, *, kind_elements: Mapping[str, str]) -> dict[str, Any]:
    """Read one XYZ frame at a time, retaining labels and compact frame metadata only."""
    frame_count = 0
    atom_count = None
    labels: list[str] | None = None
    previous_step = None
    frame_stride = None
    embedded_cell = None
    cell_frame_count = 0
    embedded_pbc = None
    pbc_frame_count = 0
    xyz_step_conflict = False
    xyz_step_count = 0
    with path.open("r", encoding="utf-8", errors="replace") as stream:
        while True:
            first = stream.readline()
            while first and not first.strip():
                first = stream.readline()
            if not first:
                break
            try:
                count = int(first.strip())
            except ValueError as exc:
                raise CP2KMetadataError(
                    "CP2K_XYZ_INVALID",
                    f"trajectory frame {frame_count} does not start with an integer atom count",
                ) from exc
            if count <= 0:
                raise CP2KMetadataError("CP2K_XYZ_INVALID", f"trajectory frame {frame_count} has no atoms")
            comment = stream.readline()
            if not comment:
                raise CP2KMetadataError("CP2K_XYZ_TRUNCATED", f"trajectory frame {frame_count} is missing its comment line")
            cell, pbc = _comment_cell(comment)
            if cell:
                cell_frame_count += 1
                if embedded_cell is None:
                    embedded_cell = cell
                elif not _cells_match(embedded_cell, cell):
                    raise CP2KMetadataError(
                        "VARIABLE_CELL_UNSUPPORTED",
                        "extended-XYZ cell vectors change between trajectory frames; current RDF/MSD adapter requires a constant cell",
                    )
            if pbc is not None:
                pbc_frame_count += 1
                if embedded_pbc is None:
                    embedded_pbc = pbc
                elif pbc != embedded_pbc:
                    raise CP2KMetadataError("CP2K_XYZ_PBC_CONFLICT", "extended-XYZ PBC flags change between frames")
            step_match = re.search(r"(?:^|[,\s])(?:i|step)\s*=\s*(\d+)", comment, re.IGNORECASE)
            if step_match:
                xyz_step_count += 1
                current_step = int(step_match.group(1))
                if previous_step is not None:
                    difference = current_step - previous_step
                    if difference <= 0 or (frame_stride is not None and difference != frame_stride):
                        xyz_step_conflict = True
                        frame_stride = None
                    elif frame_stride is None and not xyz_step_conflict:
                        frame_stride = difference
                previous_step = current_step
            frame_labels: list[str] = []
            for atom_index in range(count):
                atom_line = stream.readline()
                if not atom_line:
                    raise CP2KMetadataError(
                        "CP2K_XYZ_TRUNCATED",
                        f"trajectory frame {frame_count} ends at atom {atom_index}",
                    )
                fields = atom_line.split()
                if len(fields) < 4:
                    raise CP2KMetadataError(
                        "CP2K_XYZ_INVALID",
                        f"trajectory frame {frame_count}, atom {atom_index} requires a label and three coordinates",
                    )
                frame_labels.append(fields[0])
                for coordinate in fields[1:4]:
                    _float(coordinate, field="XYZ coordinate", source=f"frame {frame_count}")
            if atom_count is None:
                atom_count = count
                labels = frame_labels
            elif count != atom_count or frame_labels != labels:
                raise CP2KMetadataError(
                    "CP2K_XYZ_TOPOLOGY_CHANGED",
                    f"atom count/order changes in trajectory frame {frame_count}",
                )
            frame_count += 1

    if frame_count < 2 or labels is None or atom_count is None:
        raise CP2KMetadataError("CP2K_XYZ_NOT_TRAJECTORY", "registered XYZ Artifact does not contain at least two frames")
    elements = [kind_elements.get(label, label) for label in labels]
    if any(element not in _ELEMENTS for element in elements):
        unknown = sorted({label for label, element in zip(labels, elements) if element not in _ELEMENTS})
        raise CP2KMetadataError(
            "CP2K_XYZ_ELEMENT_LABEL_UNRESOLVED",
            f"trajectory labels are not element symbols and have no CP2K KIND/ELEMENT mapping: {unknown[:8]}",
        )
    if cell_frame_count not in {0, frame_count}:
        raise CP2KMetadataError("CP2K_XYZ_CELL_INCOMPLETE", "extended-XYZ cell metadata is present only in some frames")
    if pbc_frame_count not in {0, frame_count}:
        raise CP2KMetadataError("CP2K_XYZ_PBC_INCOMPLETE", "extended-XYZ PBC metadata is present only in some frames")
    counts = Counter(elements)
    return {
        "frame_count": frame_count,
        "atom_count": atom_count,
        "labels": labels,
        "elements": elements,
        "element_counts": dict(sorted(counts.items())),
        "frame_stride_steps": frame_stride,
        "frame_stride_status": (
            "conflict" if xyz_step_conflict
            else "extracted" if frame_stride is not None and xyz_step_count == frame_count
            else "unavailable"
        ),
        "embedded_cell": embedded_cell,
        "embedded_pbc": embedded_pbc,
    }


def _single_or_none(items: Sequence[Mapping[str, Any]], *, label: str, required: bool = False):
    if len(items) > 1:
        raise CP2KMetadataError(
            "CP2K_JOB_ARTIFACT_AMBIGUOUS",
            f"Job Record associates multiple {label} Artifacts; resolver will not choose by filename",
            details={"artifact_ids": [item["artifact_id"] for item in items]},
        )
    if not items:
        if required:
            raise CP2KMetadataError("CP2K_JOB_ARTIFACT_MISSING", f"Job Record has no registered {label} Artifact")
        return None
    return items[0]


def _record_source(item: Mapping[str, Any], parser_id: str, parser_version: str) -> dict[str, Any]:
    return {
        "artifact_id": item["artifact_id"], "sha256": item["sha256"],
        "format_id": item["format_id"], "role": item["role"],
        "parser_id": parser_id, "parser_version": parser_version,
    }


def _validate_cross_source(field: str, sources: Sequence[tuple[str, Any]], *, compare):
    present = [(name, value) for name, value in sources if value is not None]
    if len(present) < 2:
        return "extracted" if present else "unavailable"
    reference_name, reference = present[0]
    conflicts = [
        {"source": name, "value": value}
        for name, value in present[1:]
        if not compare(reference, value)
    ]
    if conflicts:
        raise CP2KMetadataError(
            "CP2K_METADATA_SOURCE_CONFLICT",
            f"CP2K metadata sources disagree for {field}: {reference_name}={reference!r}; "
            + "; ".join(f"{item['source']}={item['value']!r}" for item in conflicts),
            details={"field": field, "reference": {"source": reference_name, "value": reference}, "conflicts": conflicts},
        )
    return "cross_validated"


def _periodic_equal(left: Any, right: Any) -> bool:
    return _pbc(str(left)) == _pbc(str(right))



def _verified_converted_xyz(
    project_root: Path,
    trajectory: Mapping[str, Any],
    job_artifacts: Sequence[Mapping[str, Any]],
    *,
    source_format: str,
) -> bool:
    """Accept non-XYZ source formats only with hash-verified same-Job conversion lineage."""
    provenance = trajectory.get("record_provenance")
    if not isinstance(provenance, Mapping):
        return False
    conversion = provenance.get("conversion_provenance") or provenance.get("conversion")
    if not isinstance(conversion, Mapping) or conversion.get("status") != "verified":
        return False
    source_id = conversion.get("source_artifact_id")
    source_sha = str(conversion.get("source_sha256") or "").lower()
    if not isinstance(source_id, str) or not source_id or not re.fullmatch(r"[a-f0-9]{64}", source_sha):
        return False
    if str(conversion.get("source_format") or "").upper() != source_format.upper():
        return False
    if conversion.get("target_format") != "xyz_trajectory":
        return False
    if not isinstance(conversion.get("tool"), str) or not conversion["tool"].strip():
        return False
    if not isinstance(conversion.get("tool_version"), str) or not conversion["tool_version"].strip():
        return False
    if source_id not in set(trajectory.get("parent_artifact_ids") or []):
        return False
    source = next((item for item in job_artifacts if item.get("artifact_id") == source_id), None)
    if source is None or source.get("sha256") != source_sha:
        return False
    try:
        record = load_artifact_record(project_root, source_id)
        path = resolve_artifact_path(project_root, source_id)
    except (FileNotFoundError, ValueError, OSError):
        return False
    return (
        str(record.get("sha256") or "").lower() == source_sha
        and sha256_file(path).lower() == source_sha
        and record.get("format_id") == source.get("format_id")
    )


def resolve_cp2k_md_metadata(
    project_root: str | Path,
    job_artifacts: Sequence[Mapping[str, Any]],
    *,
    trajectory_artifact_id: str | None,
    upstream_job_reference: str,
    operation_id: str,
    coordinates_unwrapped: bool | None = None,
    conversion_artifacts: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resolve a CP2K MD context using only the supplied same-Job registered Artifacts.

    job_artifacts must come directly from one Pipeline Job Record. Each descriptor
    is verified by the existing Artifact Store caller and carries that Job's
    explicit job_reference, matching upstream_job_reference.
    """
    if not isinstance(upstream_job_reference, str) or not upstream_job_reference.strip():
        raise CP2KMetadataError("CP2K_JOB_REFERENCE_REQUIRED", "upstream_job_reference is required for Job-scoped metadata")
    if not isinstance(job_artifacts, Sequence) or isinstance(job_artifacts, (str, bytes)) or not job_artifacts:
        raise CP2KMetadataError("CP2K_JOB_ARTIFACTS_REQUIRED", "job_artifacts must be a non-empty Job Record Artifact list")

    root = Path(project_root)
    descriptors = list(job_artifacts)
    input_roles = {"input", "cp2k_input", "input_deck", "job_input"}
    restart_roles = {"restart", "cp2k_restart", "motion_restart", "restart_file"}
    input_files = [
        item for item in descriptors
        if item.get("format_id") == "cp2k_input" and item.get("role") in input_roles
    ]
    output_files = [item for item in descriptors if item.get("format_id") == "cp2k_output"]
    restart_files = [
        item for item in descriptors
        if item.get("role") in restart_roles
        or item.get("format_id") in {"cp2k_restart", "cp2k_motion_restart", "cp2k_restart_file"}
    ]
    energy_files = [item for item in descriptors if item.get("format_id") == "cp2k_energy_trajectory"]
    trajectory_files = [
        item for item in descriptors
        if item.get("format_id") == "xyz_trajectory"
        and item.get("role") in {"trajectory", "position_trajectory", "positions", "force_trajectory", "forces"}
    ]
    input_artifact = _single_or_none(input_files, label="CP2K .inp", required=True)
    if trajectory_artifact_id:
        trajectory_matches = [item for item in trajectory_files if item["artifact_id"] == trajectory_artifact_id]
    else:
        trajectory_matches = [
            item for item in trajectory_files
            if item.get("role") in {"position_trajectory", "positions", "trajectory"}
        ]
    trajectory_artifact = _single_or_none(trajectory_matches, label="position trajectory", required=True)
    if trajectory_artifact.get("role") in {"force_trajectory", "forces"}:
        raise CP2KMetadataError(
            "CP2K_FORCE_TRAJECTORY_NOT_POSITION",
            "selected XYZ Artifact is registered as a force trajectory; RDF/MSD require position coordinates",
        )

    input_path = Path(input_artifact["path"])
    parsed_input = _parse_cp2k_text(input_path, source_kind="input")
    declared_trajectory_format = str(parsed_input.get("trajectory_format") or "").upper()
    if declared_trajectory_format not in {"XMOL", "XYZ"} and not _verified_converted_xyz(
        root, trajectory_artifact, conversion_artifacts or descriptors, source_format=declared_trajectory_format
    ):
        raise CP2KMetadataError(
            "CP2K_TRAJECTORY_FORMAT_MISMATCH",
            f"CP2K input declares trajectory FORMAT={declared_trajectory_format or 'unknown'}, "
            "but the registered position Artifact is XYZ without verified same-Job conversion provenance",
            details={"declared_format": declared_trajectory_format or None, "target_artifact_id": trajectory_artifact["artifact_id"]},
        )
    if parsed_input.get("run_type") != "MD":
        raise CP2KMetadataError(
            "CP2K_JOB_NOT_MD",
            f"associated CP2K input RUN_TYPE is {parsed_input.get('run_type')!r}, not MD",
        )
    if parsed_input.get("cell_file_name"):
        raise CP2KMetadataError(
            "CP2K_EXTERNAL_CELL_UNRESOLVED",
            parsed_input.get("cell_unavailable_reason") or "CP2K cell is defined in an external file not parsed by this adapter",
        )

    output_artifact = _single_or_none(output_files, label="CP2K .out")
    parsed_output = _scan_cp2k_output(Path(output_artifact["path"])) if output_artifact else None
    if parsed_output and parsed_output.get("run_type") not in {None, "MD"}:
        raise CP2KMetadataError(
            "CP2K_METADATA_SOURCE_CONFLICT",
            f"CP2K .inp declares RUN_TYPE=MD but associated .out reports RUN_TYPE={parsed_output.get('run_type')}",
            details={"field": "run_type", "input": "MD", "output": parsed_output.get("run_type")},
        )
    if parsed_output and parsed_output.get("ensemble") not in {None, parsed_input.get("ensemble")}:
        raise CP2KMetadataError(
            "CP2K_METADATA_SOURCE_CONFLICT",
            f"CP2K .inp/.out disagree on MD ensemble: {parsed_input.get('ensemble')} vs {parsed_output.get('ensemble')}",
            details={"field": "ensemble", "input": parsed_input.get("ensemble"), "output": parsed_output.get("ensemble")},
        )
    restart_artifact = _single_or_none(restart_files, label="CP2K motion .restart")
    parsed_restart = _parse_cp2k_text(Path(restart_artifact["path"]), source_kind="restart") if restart_artifact else None
    energy_artifact = _single_or_none(energy_files, label="CP2K .ener")
    parsed_energy = None
    warnings: list[str] = []
    if energy_artifact:
        try:
            from .md_readers import read_cp2k_energy_artifact

            parsed_energy = read_cp2k_energy_artifact(root, energy_artifact["artifact_id"])
        except Exception as exc:
            warnings.append(f"CP2K .ener metadata read unavailable: {type(exc).__name__}: {exc}")

    xyz = _scan_xyz(Path(trajectory_artifact["path"]), kind_elements=parsed_input.get("kind_elements", {}))
    for label_source, source_labels, error_code in (
        ("CP2K input", parsed_input.get("coordinate_labels", []), "CP2K_INPUT_TOPOLOGY_CONFLICT"),
        ("CP2K restart", parsed_restart.get("coordinate_labels", []) if parsed_restart else [], "CP2K_RESTART_TOPOLOGY_CONFLICT"),
    ):
        if source_labels:
            source_elements = [parsed_input.get("kind_elements", {}).get(label, label) for label in source_labels]
            if len(source_elements) != xyz["atom_count"] or source_elements != xyz["elements"]:
                raise CP2KMetadataError(
                    error_code,
                    f"associated {label_source} atom count/order does not match the position XYZ trajectory",
                    details={"source_atom_count": len(source_elements), "trajectory_atom_count": xyz["atom_count"]},
                )
    if parsed_input.get("trajectory_section") is False and trajectory_artifact.get("role") == "trajectory":
        raise CP2KMetadataError(
            "CP2K_TRAJECTORY_ROLE_AMBIGUOUS",
            "registered role 'trajectory' is not sufficient without CP2K MOTION/PRINT/TRAJECTORY settings; "
            "register the semantic role as position_trajectory only when the Job Record establishes that meaning",
        )
    if parsed_input.get("trajectory_labels_available") is False:
        raise CP2KMetadataError(
            "CP2K_TRAJECTORY_LABELS_UNAVAILABLE",
            "CP2K trajectory FORMAT does not carry element labels; xyz_atom_labels topology cannot be built",
        )
    output_atoms = parsed_output.get("atoms") if parsed_output else None
    if output_atoms and (
        output_atoms.get("atom_count") != xyz["atom_count"]
        or output_atoms.get("element_order") != xyz["elements"]
    ):
        raise CP2KMetadataError(
            "CP2K_OUTPUT_TOPOLOGY_CONFLICT",
            "CP2K .out atomic-coordinate element order/count disagrees with position XYZ",
            details={
                "field": "atom_topology",
                "output": output_atoms,
                "position_xyz": {"atom_count": xyz["atom_count"], "element_order": xyz["elements"]},
            },
        )

    input_cell = parsed_input.get("cell")
    output_cell = parsed_output.get("cell") if parsed_output else None
    restart_cell = parsed_restart.get("cell") if parsed_restart else None
    xyz_cell = xyz.get("embedded_cell")
    ensemble = parsed_input.get("ensemble")
    variable_cell_ensembles = {"NPT_F", "NPT_I", "NPT_IA", "NPE_F", "NPE_I", "MSST", "MSST_DAMPED", "HYDROSTATICSHOCK"}
    constant_cell = ensemble not in variable_cell_ensembles
    cell_sources = [
        ("cp2k_input", input_cell), ("cp2k_output", output_cell),
        ("cp2k_restart", restart_cell), ("position_xyz", xyz_cell),
    ]
    present_cells = [value for _, value in cell_sources if value is not None]
    if parsed_output and not parsed_output.get("cell_constant", True):
        constant_cell = False
    if input_cell and restart_cell and ensemble not in variable_cell_ensembles:
        if not _cells_match(input_cell, restart_cell):
            raise CP2KMetadataError(
                "CP2K_METADATA_SOURCE_CONFLICT",
                "fixed-cell CP2K input and motion restart disagree on CELL; restart is not silently preferred",
                details={"field": "cell", "input": input_cell, "restart": restart_cell},
            )
    if input_cell and output_cell and not _cells_match(input_cell, output_cell):
        if ensemble in variable_cell_ensembles:
            constant_cell = False
        else:
            raise CP2KMetadataError(
                "CP2K_METADATA_SOURCE_CONFLICT",
                "CP2K .inp and .out report different cells for a fixed-cell ensemble",
                details={"field": "cell", "input": input_cell, "output": output_cell},
            )
    if input_cell and xyz_cell and not _cells_match(input_cell, xyz_cell):
        raise CP2KMetadataError(
            "CP2K_METADATA_SOURCE_CONFLICT",
            "CP2K .inp cell and embedded trajectory cell disagree",
            details={"field": "cell", "input": input_cell, "trajectory": xyz_cell},
        )
    if restart_cell and output_cell and not _cells_match(restart_cell, output_cell) and ensemble not in variable_cell_ensembles:
        raise CP2KMetadataError(
            "CP2K_METADATA_SOURCE_CONFLICT",
            "CP2K restart and .out cell values disagree for a fixed-cell ensemble",
            details={"field": "cell", "restart": restart_cell, "output": output_cell},
        )
    if restart_cell and xyz_cell and not _cells_match(restart_cell, xyz_cell) and ensemble not in variable_cell_ensembles:
        raise CP2KMetadataError(
            "CP2K_METADATA_SOURCE_CONFLICT",
            "CP2K restart and embedded trajectory cell values disagree for a fixed-cell ensemble",
            details={"field": "cell", "restart": restart_cell, "trajectory": xyz_cell},
        )
    if output_cell and xyz_cell and not _cells_match(output_cell, xyz_cell):
        raise CP2KMetadataError(
            "CP2K_METADATA_SOURCE_CONFLICT",
            "CP2K .out cell and embedded trajectory cell disagree",
            details={"field": "cell", "output": output_cell, "trajectory": xyz_cell},
        )
    if not constant_cell:
        raise CP2KMetadataError(
            "VARIABLE_CELL_UNSUPPORTED",
            "the associated CP2K Job shows a variable cell; current Data_analysis RDF/MSD adapter requires a constant cell",
        )
    # A restart is a final-state checkpoint, not sufficient evidence of the
    # initial/constant simulation cell by itself. Prefer the input declaration,
    # then observed output or per-frame trajectory cell. Restart is cross-check only.
    selected_cell = next(
        (value for value in (input_cell, output_cell, xyz_cell) if value is not None),
        None,
    )

    periodic_sources = [
        ("cp2k_input", parsed_input.get("periodic")),
        ("cp2k_output", parsed_output.get("periodic") if parsed_output else None),
    ]
    periodic_sources = [(name, value) for name, value in periodic_sources if value is not None]
    if xyz.get("embedded_pbc") is not None:
        periodic_sources.append(("position_xyz", "".join(
            axis for axis, enabled in zip("XYZ", xyz["embedded_pbc"]) if enabled
        ) or "NONE"))
    if parsed_restart and parsed_restart.get("periodic") is not None:
        periodic_sources.append(("cp2k_restart", parsed_restart["periodic"]))
    periodic_status = _validate_cross_source("pbc", periodic_sources, compare=_periodic_equal)
    selected_periodic = periodic_sources[0][1] if periodic_sources else None
    pbc = _pbc(selected_periodic) if selected_periodic else None
    if pbc is not None and pbc != [True, True, True]:
        raise CP2KMetadataError(
            "CP2K_PARTIAL_PBC_UNSUPPORTED",
            f"CP2K Job declares PERIODIC={selected_periodic}; current RDF/MSD adapter requires XYZ periodicity and will not rewrite this setting",
            details={"field": "pbc", "periodic": selected_periodic, "pbc": pbc},
        )

    timestep_sources = [
        ("cp2k_input", parsed_input.get("timestep_fs")),
        ("cp2k_output", parsed_output.get("timestep_fs") if parsed_output else None),
    ]
    try:
        timestep_status = _validate_cross_source(
            "md_timestep_fs",
            timestep_sources,
            compare=lambda a, b: math.isclose(float(a), float(b), rel_tol=TIMESTEP_RTOL, abs_tol=TIMESTEP_ATOL_FS),
        )
        timestep_fs = next((value for _, value in timestep_sources if value is not None), None)
        if len(timestep_sources) > 1:
            timestep_status = "cross_validated"
        elif timestep_sources and timestep_sources[0][0] == "cp2k_input":
            timestep_status = parsed_input.get("timestep_status", timestep_status)
    except CP2KMetadataError as exc:
        if operation_id != "md.rdf":
            raise
        timestep_status = "conflict"
        timestep_fs = None
        warnings.append(f"RDF does not require MD timestep; source conflict retained in provenance: {exc.message}")

    energy_interval_fs = None
    energy_sampling_steps = None
    if parsed_energy:
        times = parsed_energy.get("time_fs", [])
        steps = parsed_energy.get("step", [])
        if len(times) >= 2 and len(steps) == len(times):
            deltas = [int(b) - int(a) for a, b in zip(steps, steps[1:])]
            invalid_energy_steps = any(delta <= 0 for delta in deltas)
            if invalid_energy_steps:
                if operation_id == "md.msd":
                    raise CP2KMetadataError("CP2K_ENERGY_STEP_SEQUENCE_INVALID", ".ener MD step values must strictly increase")
                warnings.append("RDF does not require the .ener time axis; non-increasing .ener step values were not used")
            rates = [] if invalid_energy_steps else [
                (float(t1) - float(t0)) / delta
                for delta, t0, t1 in zip(deltas, times, times[1:])
            ]
            if rates and all(
                math.isclose(rates[0], value, rel_tol=TIMESTEP_RTOL, abs_tol=TIMESTEP_ATOL_FS)
                for value in rates[1:]
            ):
                energy_interval_fs = rates[0]
                energy_sampling_steps = sorted(set(deltas))
                if timestep_fs is not None and not math.isclose(
                    energy_interval_fs, float(timestep_fs), rel_tol=TIMESTEP_RTOL, abs_tol=TIMESTEP_ATOL_FS
                ):
                    message = (
                        f".ener time/step slope is {energy_interval_fs:g} fs per MD step but "
                        f"CP2K input/output TIMESTEP is {timestep_fs:g} fs"
                    )
                    if operation_id == "md.msd":
                        raise CP2KMetadataError(
                            "CP2K_ENERGY_TIMESTEP_CONFLICT",
                            message,
                            details={"field": "md_timestep_fs", "energy_fs_per_step": energy_interval_fs, "cp2k_timestep_fs": timestep_fs},
                        )
                    warnings.append("RDF does not require the .ener time axis; " + message)
            elif rates:
                message = ".ener time/step increments are not constant; timestep cannot be cross-validated"
                if operation_id == "md.msd":
                    raise CP2KMetadataError("CP2K_ENERGY_TIME_AXIS_INVALID", message)
                warnings.append("RDF does not require the .ener time axis; " + message)

    stride_sources = []
    input_stride = parsed_input.get("trajectory_stride")
    if input_stride is not None:
        stride_sources.append(("cp2k_input", input_stride))
    if xyz.get("frame_stride_status") == "extracted" and xyz.get("frame_stride_steps") is not None:
        stride_sources.append(("position_xyz_step_index", xyz["frame_stride_steps"]))
    if xyz.get("frame_stride_status") == "conflict":
        if operation_id == "md.msd":
            raise CP2KMetadataError(
                "CP2K_XYZ_STEP_SEQUENCE_INVALID",
                "position XYZ step indexes are not strictly increasing at a constant stride",
            )
        warnings.append("RDF does not require trajectory step indexes; inconsistent XYZ step indexes were not used")
    try:
        stride_status = _validate_cross_source(
            "trajectory_frame_stride_steps", stride_sources, compare=lambda a, b: int(a) == int(b)
        )
        if len(stride_sources) > 1:
            stride_status = "cross_validated"
        elif input_stride is not None:
            stride_status = parsed_input.get("trajectory_stride_status", stride_status)
        elif xyz.get("frame_stride_steps") is not None:
            stride_status = "extracted"
        frame_stride = next((int(value) for _, value in stride_sources if value is not None), None)
    except CP2KMetadataError as exc:
        if operation_id != "md.rdf":
            raise
        stride_status = "conflict"
        frame_stride = None
        warnings.append(f"RDF does not require trajectory sampling interval; source conflict retained in provenance: {exc.message}")
    if frame_stride is None:
        warnings.append("trajectory frame sampling interval is unavailable because neither EACH/MD nor XYZ step indexes were present")

    if parsed_output and parsed_output.get("program_status") != "completed":
        warnings.append(f"CP2K .out termination status: {parsed_output.get('program_status')}")
    trajectory_unit = parsed_input.get("trajectory_unit")
    if trajectory_unit is not None:
        _length_factor(trajectory_unit, source=str(input_path), field="MOTION/PRINT/TRAJECTORY/UNIT")
        if trajectory_unit.upper() not in {"ANGSTROM", "ANGSTROMS", "A", "Å"}:
            raise CP2KMetadataError(
                "CP2K_POSITION_UNIT_UNSUPPORTED",
                f"CP2K position trajectory unit {trajectory_unit!r} is not Angstrom; coordinate conversion is not part of this adapter",
            )

    source_records = [
        _record_source(input_artifact, PARSER_ID + ".input", PARSER_VERSION),
        _record_source(trajectory_artifact, PARSER_ID + ".xyz", PARSER_VERSION),
    ]
    for item in (output_artifact, restart_artifact, energy_artifact):
        if item:
            parser_name = (
                PARSER_ID + ".output" if item is output_artifact
                else PARSER_ID + ".restart" if item is restart_artifact
                else "chem-scitoolkit-cp2k-energy"
            )
            version = PARSER_VERSION
            if item is energy_artifact:
                version = str(parsed_energy.get("reader_version") if parsed_energy else "unavailable")
            source_records.append(_record_source(item, parser_name, version))

    field_provenance = {
        "trajectory_role": {
            "status": "cross_validated" if parsed_input.get("trajectory_section") else "extracted",
            "sources": [trajectory_artifact["artifact_id"], input_artifact["artifact_id"]],
        },
        "atom_topology": {
            "status": "cross_validated" if output_atoms or parsed_input.get("coordinate_labels") or (
                parsed_restart and parsed_restart.get("coordinate_labels")
            ) else "extracted",
            "sources": [
                artifact_id for artifact_id, present in (
                    (trajectory_artifact["artifact_id"], True),
                    (input_artifact["artifact_id"], bool(parsed_input.get("coordinate_labels"))),
                    (output_artifact["artifact_id"] if output_artifact else None, bool(output_atoms)),
                    (restart_artifact["artifact_id"] if restart_artifact else None, bool(
                        parsed_restart and parsed_restart.get("coordinate_labels")
                    )),
                ) if present and artifact_id is not None
            ],
            "method": "stable XYZ element-label order across frames; cross-checked against CP2K input/restart coordinates and the CP2K output ATOMIC COORDINATES table when present",
        },
        "cell": {
            "status": (
                "cross_validated" if selected_cell is not None and len(present_cells) > 1
                else "extracted" if selected_cell is not None
                else "unavailable"
            ),
            "sources": (
                [
                    item["artifact_id"]
                    for name, value in cell_sources if value is not None
                    for item in ({
                        "cp2k_input": input_artifact,
                        "cp2k_output": output_artifact,
                        "cp2k_restart": restart_artifact,
                        "position_xyz": trajectory_artifact,
                    }[name],)
                    if item is not None
                ]
                if selected_cell is not None else []
            ),
            "unit_status": selected_cell.get("unit_status") if selected_cell else "unavailable",
            "angles_status": selected_cell.get("angles_status", "unavailable") if selected_cell else "unavailable",
        },
        "pbc": {
            "status": (
                "cross_validated" if len(periodic_sources) > 1
                else "defaulted" if parsed_input.get("periodic_status") == "defaulted" and periodic_sources
                else periodic_status
            ),
            "sources": [name for name, _ in periodic_sources],
        },
        "position_unit": {
            "status": parsed_input.get("trajectory_unit_status", "unavailable"),
            "source_artifact_id": input_artifact["artifact_id"] if trajectory_unit else None,
            "basis": "CP2K 2025.2 MOTION/PRINT/TRAJECTORY/UNIT",
        },
        "md_timestep_fs": {
            "status": timestep_status,
            "sources": [name for name, value in timestep_sources if value is not None],
            "energy_cross_check": energy_interval_fs,
        },
        "trajectory_frame_stride_steps": {
            "status": "conflict" if xyz.get("frame_stride_status") == "conflict" else stride_status,
            "sources": [name for name, _ in stride_sources],
        },
        "coordinates_wrapped": {
            "status": "caller_supplied" if operation_id == "md.msd" and isinstance(coordinates_unwrapped, bool) else "unavailable",
            "source": "explicit caller declaration" if operation_id == "md.msd" and isinstance(coordinates_unwrapped, bool) else None,
            "reason": None if operation_id == "md.msd" and isinstance(coordinates_unwrapped, bool) else "the supplied CP2K input/output/restart/XYZ fields do not explicitly establish a wrapping convention",
        },
    }
    cell_for_metadata = None
    if selected_cell is not None:
        if "vectors_angstrom" in selected_cell:
            cell_for_metadata = {"mode": "constant", "vectors_angstrom": selected_cell["vectors_angstrom"]}
        else:
            cell_for_metadata = {"mode": "constant", "dimensions_angstrom": selected_cell["dimensions_angstrom"]}

    if operation_id == "md.msd" and not isinstance(coordinates_unwrapped, bool):
        raise CP2KMetadataError(
            "CP2K_COORDINATE_WRAPPING_UNSPECIFIED",
            "MSD requires an explicit wrapped/unwrapped declaration; the associated CP2K Job files do not establish this convention and the resolver will not infer it",
            details={"field": "coordinates_unwrapped", "sources": [item["artifact_id"] for item in source_records]},
        )
    operation_metadata: dict[str, Any] = {
        "trajectory_artifact_id": trajectory_artifact["artifact_id"],
        "trajectory_role": "positions",
        "topology": {
            "mode": "xyz_atom_labels",
            "atom_count": xyz["atom_count"],
            "element_labels": xyz["elements"],
        },
    }
    if operation_id == "md.msd":
        operation_metadata["coordinates_unwrapped"] = coordinates_unwrapped
    if cell_for_metadata is not None:
        operation_metadata["cell"] = cell_for_metadata
    if pbc is not None:
        operation_metadata["pbc"] = pbc
    if trajectory_unit is not None:
        operation_metadata["units"] = {"length": "angstrom"}
    if operation_id == "md.msd" and timestep_fs is not None and frame_stride is not None:
        operation_metadata["time_basis"] = {
            "time_step_ps": float(timestep_fs) * frame_stride / 1000.0,
            "unit": "ps",
        }

    return {
        "schema_version": "1.0.0",
        "job_reference": upstream_job_reference,
        "trajectory_artifact_id": trajectory_artifact["artifact_id"],
        "trajectory_role": "positions",
        "frame_count": xyz["frame_count"],
        "atom_count": xyz["atom_count"],
        "atom_labels": xyz["labels"],
        "element_order": xyz["elements"],
        "element_counts": xyz["element_counts"],
        "cell": selected_cell,
        "cell_constant": constant_cell,
        "periodic": selected_periodic,
        "pbc": pbc,
        "position_unit": trajectory_unit.lower() if trajectory_unit else None,
        "position_unit_status": parsed_input.get("trajectory_unit_status"),
        "md_timestep_fs": timestep_fs,
        "md_timestep_status": timestep_status,
        "energy_time_axis": (
            {
                "record_count": len(parsed_energy.get("step", [])),
                "first_step": parsed_energy["step"][0],
                "last_step": parsed_energy["step"][-1],
                "first_time_fs": parsed_energy["time_fs"][0],
                "last_time_fs": parsed_energy["time_fs"][-1],
                "unique_step_differences": energy_sampling_steps,
                "time_per_md_step_fs": energy_interval_fs,
            }
            if parsed_energy and parsed_energy.get("step") and parsed_energy.get("time_fs")
            else None
        ),
        "trajectory_frame_stride_steps": frame_stride,
        "trajectory_frame_interval_ps": (
            float(timestep_fs) * frame_stride / 1000.0
            if timestep_fs is not None and frame_stride is not None else None
        ),
        "coordinates_unwrapped": coordinates_unwrapped if operation_id == "md.msd" else None,
        "field_provenance": field_provenance,
        "sources": source_records,
        "warnings": warnings,
        "limitations": [
            "CP2K .out is scanned line-by-line; only recognized MD/cell/status lines are retained.",
            "The resolver does not infer coordinate wrapping from coordinate magnitudes or filenames.",
            "Only registered Job Artifacts explicitly associated by the Job Record are considered.",
            "Current RDF/MSD adapter supports only constant-cell, fully periodic XYZ positions.",
        ],
        "parser": {"parser_id": PARSER_ID, "version": PARSER_VERSION},
        "cp2k_input": {
            "run_type": parsed_input.get("run_type"),
            "ensemble": parsed_input.get("ensemble"),
            "ensemble_status": parsed_input.get("ensemble_status"),
            "timestep_status": parsed_input.get("timestep_status"),
            "trajectory_stride_status": parsed_input.get("trajectory_stride_status"),
        },
        "cp2k_output": {
            "program_status": parsed_output.get("program_status") if parsed_output else None,
            "recognized_lines": parsed_output.get("recognized_lines") if parsed_output else None,
            "atoms": parsed_output.get("atoms") if parsed_output else None,
        },
        "operation_metadata": operation_metadata,
    }
