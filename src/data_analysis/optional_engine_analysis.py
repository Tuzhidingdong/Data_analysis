"""Independent ReacNetGenerator and Phonopy analysis adapters.

Optional scientific engines are imported lazily. Missing dependencies produce a
machine-readable BLOCKED result; source files are never modified or overwritten.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

SCHEMA_VERSION = "1.0.0"
_OPERATION_VERSION = "1.0.0"


class OptionalAnalysisError(ValueError):
    """Invalid adapter input or unsupported optional-engine output."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _blocked(engine: str, package: str, reason: str, extra: str) -> dict[str, Any]:
    return {
        "status": "BLOCKED",
        "engine": engine,
        "dependency": package,
        "install_extra": extra,
        "dependency_install": f"python -m pip install -e '.[{extra}]'",
        "reason": reason,
    }


def _write_outputs(
    output_dir: str | Path,
    engine: str,
    rows: Sequence[Sequence[Any]],
    summary: Mapping[str, Any],
) -> dict[str, Any]:
    target = Path(output_dir).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    csv_path = target / "source_data.csv"
    json_path = target / "analysis_summary.json"
    if csv_path.exists() or json_path.exists():
        raise FileExistsError("refusing to overwrite existing analysis outputs")
    with csv_path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["record_type", "label", "x", "x_unit", "y", "y_unit", "source"])
        writer.writerows(rows)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "operation_version": _OPERATION_VERSION,
        "engine": engine,
        **dict(summary),
        "source_data": {"path": csv_path.name, "sha256": _sha256(csv_path)},
    }
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return {
        "status": "completed",
        "engine": engine,
        "source_data_csv": str(csv_path),
        "analysis_summary_json": str(json_path),
        "summary": payload,
    }


def _version(package: str) -> str | None:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def _read_text_records(path: Path) -> list[str]:
    if not path.is_file():
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def _reacnet_artifact_lines(artifacts: Mapping[str, Any], key: str) -> list[str]:
    value = artifacts.get(key)
    if value is None:
        return []
    if isinstance(value, (str, Path)):
        return _read_text_records(Path(value))
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [str(item) for item in value]
    return []


def analyze_reacnet(
    input_path: str | Path,
    output_dir: str | Path,
    *,
    atom_names: Sequence[str],
    input_type: str = "bond",
    run_hmm: bool = False,
    step_interval: int = 1,
) -> dict[str, Any]:
    """Run ReacNetGenerator on one LAMMPS dump or ReaxFF bond-order file."""
    source = Path(input_path).expanduser().resolve(strict=True)
    if input_type not in {"bond", "dump"}:
        raise OptionalAnalysisError("input_type must be 'bond' or 'dump'")
    if not atom_names or any(not isinstance(item, str) or not item.strip() for item in atom_names):
        raise OptionalAnalysisError("atom_names must be a non-empty sequence of element names")
    if type(step_interval) is not int or step_interval < 1:
        raise OptionalAnalysisError("step_interval must be a positive integer")
    try:
        from reacnetgenerator import run as run_reacnet
    except ImportError:
        return _blocked("reacnetgenerator", "reacnetgenerator", "optional Python package is not installed", "reacnet")

    target = Path(output_dir).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    result = run_reacnet(
        input_path=str(source),
        output_dir=str(target / "reacnet_artifacts"),
        input_type=input_type,
        atomname=list(atom_names),
        items=("species", "reactions"),
        runHMM=bool(run_hmm),
        stepinterval=step_interval,
    )
    if not isinstance(result, Mapping):
        raise OptionalAnalysisError("ReacNetGenerator run() must return an artifact mapping")
    artifacts = result.get("artifacts", {})
    if not isinstance(artifacts, Mapping):
        raise OptionalAnalysisError("ReacNetGenerator result has no artifacts mapping")

    species_lines = _reacnet_artifact_lines(artifacts, "species")
    reaction_lines = _reacnet_artifact_lines(artifacts, "reactions")
    if not species_lines and not reaction_lines:
        raise OptionalAnalysisError(
            "ReacNetGenerator produced no semantic species/reactions artifacts; "
            "refusing to report an empty successful analysis"
        )
    rows: list[list[Any]] = []
    for line in species_lines:
        rows.append(["species", line, "", "", "", "", "ReacNetGenerator"])
    for line in reaction_lines:
        rows.append(["reaction_path", line, "", "", "", "", "ReacNetGenerator"])
    return _write_outputs(
        target,
        "reacnetgenerator",
        rows,
        {
            "status": "completed",
            "input": {"path": str(source), "sha256": _sha256(source), "format": input_type},
            "atom_names": list(atom_names),
            "parameters": {"run_hmm": bool(run_hmm), "step_interval": step_interval},
            "species": species_lines,
            "reaction_paths": reaction_lines,
            "software_version": result.get("version") or _version("reacnetgenerator"),
            "producer_provenance": result.get("provenance", {}),
            "limitations": ["Species and reaction records are preserved as emitted by ReacNetGenerator."],
        },
    )


def _as_finite_list(values: Any, label: str) -> list[float]:
    try:
        result = [float(value) for value in values]
    except (TypeError, ValueError) as exc:
        raise OptionalAnalysisError(f"Phonopy returned invalid {label}") from exc
    if any(not math.isfinite(value) for value in result):
        raise OptionalAnalysisError(f"Phonopy returned non-finite {label}")
    return result


def analyze_phonopy(
    phonopy_yaml: str | Path,
    output_dir: str | Path,
    *,
    force_sets: str | Path | None = None,
    mesh: Sequence[int] = (20, 20, 20),
    temperature_min: float = 0.0,
    temperature_max: float = 1000.0,
    temperature_step: float = 10.0,
) -> dict[str, Any]:
    """Calculate phonon DOS and harmonic thermal properties from Phonopy inputs."""
    yaml_path = Path(phonopy_yaml).expanduser().resolve(strict=True)
    force_path = Path(force_sets).expanduser().resolve(strict=True) if force_sets else None
    if len(mesh) != 3 or any(type(value) is not int or value < 1 for value in mesh):
        raise OptionalAnalysisError("mesh must contain three positive integers")
    if not all(math.isfinite(float(value)) for value in
               (temperature_min, temperature_max, temperature_step)):
        raise OptionalAnalysisError("temperature range must be finite")
    if temperature_min < 0 or temperature_max < temperature_min or temperature_step <= 0:
        raise OptionalAnalysisError("invalid temperature range")
    try:
        import phonopy
    except ImportError:
        return _blocked("phonopy", "phonopy", "optional Python package is not installed", "phonopy")

    load_kwargs: dict[str, Any] = {"phonopy_yaml": str(yaml_path)}
    if force_path is not None:
        load_kwargs["force_sets_filename"] = str(force_path)
    phonon = phonopy.load(**load_kwargs)
    phonon.run_mesh(list(mesh))
    dos_result = phonon.run_total_dos()
    if dos_result is None:  # Compatibility with Phonopy releases exposing result properties.
        dos_result = getattr(phonon, "total_dos", None)
    thermal_result = phonon.run_thermal_properties(
        t_min=float(temperature_min), t_max=float(temperature_max), t_step=float(temperature_step)
    )
    if thermal_result is None:
        thermal_result = getattr(phonon, "thermal_properties", None)
    if dos_result is None or thermal_result is None:
        raise OptionalAnalysisError("Phonopy did not expose DOS and thermal-property results")
    frequencies = _as_finite_list(dos_result.frequency_points, "DOS frequency points")
    dos = _as_finite_list(dos_result.dos, "DOS")
    if len(frequencies) != len(dos) or not frequencies:
        raise OptionalAnalysisError("Phonopy DOS arrays are empty or have mismatched lengths")
    temperatures = _as_finite_list(thermal_result.temperatures, "temperatures")
    free_energy = _as_finite_list(thermal_result.free_energy, "free energy")
    entropy = _as_finite_list(thermal_result.entropy, "entropy")
    heat_capacity = _as_finite_list(thermal_result.heat_capacity, "heat capacity")
    lengths = {len(temperatures), len(free_energy), len(entropy), len(heat_capacity)}
    if len(lengths) != 1 or not temperatures:
        raise OptionalAnalysisError("Phonopy thermal-property arrays are empty or have mismatched lengths")
    zpe = getattr(thermal_result, "zero_point_energy", None)
    zpe_value = float(zpe) if zpe is not None else None
    if zpe_value is not None and not math.isfinite(zpe_value):
        raise OptionalAnalysisError("Phonopy returned non-finite zero-point energy")

    rows: list[list[Any]] = []
    for frequency, value in zip(frequencies, dos):
        rows.append(["phonon_dos", "total_dos", frequency, "THz", value, "states/THz", "Phonopy"])
    for temperature, free, ent, capacity in zip(temperatures, free_energy, entropy, heat_capacity):
        rows.extend([
            ["thermal", "helmholtz_free_energy", temperature, "K", free, "kJ/mol", "Phonopy"],
            ["thermal", "entropy", temperature, "K", ent, "J/K/mol", "Phonopy"],
            ["thermal", "heat_capacity_cv", temperature, "K", capacity, "J/K/mol", "Phonopy"],
        ])
    if zpe_value is not None:
        rows.append(["thermal_scalar", "zero_point_energy", "", "", zpe_value, "kJ/mol", "Phonopy"])
    return _write_outputs(
        output_dir,
        "phonopy",
        rows,
        {
            "status": "completed",
            "inputs": {
                "phonopy_yaml": {"path": str(yaml_path), "sha256": _sha256(yaml_path)},
                "force_sets": ({"path": str(force_path), "sha256": _sha256(force_path)}
                               if force_path else None),
            },
            "mesh": list(mesh),
            "dos": {"frequency_unit": "THz", "density_unit": "states/THz",
                    "point_count": len(frequencies)},
            "thermodynamics": {
                "temperature_unit": "K",
                "free_energy_unit": "kJ/mol",
                "entropy_unit": "J/K/mol",
                "heat_capacity_unit": "J/K/mol",
                "zero_point_energy": zpe_value,
                "zero_point_energy_unit": "kJ/mol" if zpe_value is not None else None,
                "temperatures": temperatures,
                "free_energy": free_energy,
                "entropy": entropy,
                "heat_capacity_cv": heat_capacity,
            },
            "software_version": getattr(phonopy, "__version__", None) or _version("phonopy"),
            "limitations": ["Harmonic phonon thermodynamics; validity depends on supplied force constants and structure."],
        },
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="engine", required=True)
    reacnet = subparsers.add_parser("reacnet")
    reacnet.add_argument("--input", required=True, type=Path)
    reacnet.add_argument("--input-type", choices=("dump", "bond"), default="bond")
    reacnet.add_argument("--atom-names", nargs="+", required=True)
    reacnet.add_argument("--output-dir", required=True, type=Path)
    phonon = subparsers.add_parser("phonopy")
    phonon.add_argument("--yaml", required=True, type=Path)
    phonon.add_argument("--force-sets", type=Path)
    phonon.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    if args.engine == "reacnet":
        result = analyze_reacnet(args.input, args.output_dir, atom_names=args.atom_names,
                                 input_type=args.input_type)
    else:
        result = analyze_phonopy(args.yaml, args.output_dir, force_sets=args.force_sets)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") == "completed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
