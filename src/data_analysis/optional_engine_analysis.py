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


def _ensure_output_available(target: Path) -> None:
    """Fail before an engine runs if standardized outputs already exist."""
    if (target / "source_data.csv").exists() or (target / "analysis_summary.json").exists():
        raise FileExistsError("refusing to overwrite existing analysis outputs")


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
    # Validate serializability before creating either output, avoiding a CSV-only
    # partial result when optional-engine provenance contains unsupported values.
    json.dumps(dict(summary), ensure_ascii=False, allow_nan=False)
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
    with json_path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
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


def _reacnet_artifact_path(
    artifacts: Mapping[str, Any], key: str, base_dir: Path, *, required: bool = False
) -> Path | None:
    """Resolve an artifact path relative to ReacNetGenerator's output directory."""
    value = artifacts.get(key)
    if value is None:
        if required:
            raise OptionalAnalysisError(f"ReacNetGenerator did not return required '{key}' artifact")
        return None
    if not isinstance(value, (str, Path)):
        raise OptionalAnalysisError(f"ReacNetGenerator artifact '{key}' must be a file path")
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    if not path.exists():
        if required:
            raise OptionalAnalysisError(f"ReacNetGenerator artifact '{key}' is missing: {path}")
        return None
    path = path.resolve(strict=True)
    if not path.is_file():
        raise OptionalAnalysisError(f"ReacNetGenerator artifact '{key}' is not a file: {path}")
    return path


def _count_values(
    values: Any, label: str, *, non_negative: bool = True
) -> list[int]:
    numeric = _as_finite_list(values, label)
    if any(not value.is_integer() or (non_negative and value < 0) for value in numeric):
        qualifier = "non-negative integer" if non_negative else "integer"
        raise OptionalAnalysisError(
            f"ReacNetGenerator returned invalid {qualifier} values for {label}"
        )
    return [int(value) for value in numeric]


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
    if not source.is_file():
        raise OptionalAnalysisError("ReacNetGenerator input must be a file")
    if isinstance(atom_names, (str, bytes)) or not atom_names:
        raise OptionalAnalysisError("atom_names must be a non-empty sequence of element names")
    if type(run_hmm) is not bool:
        raise OptionalAnalysisError("run_hmm must be a boolean")
    if input_type not in {"bond", "dump"}:
        raise OptionalAnalysisError("input_type must be 'bond' or 'dump'")
    if any(not isinstance(item, str) or not item.strip() for item in atom_names):
        raise OptionalAnalysisError("atom_names must be a non-empty sequence of element names")
    if type(step_interval) is not int or step_interval < 1:
        raise OptionalAnalysisError("step_interval must be a positive integer")
    try:
        from reacnetgenerator import ReacNetGenerator
        from reacnetgenerator.tools import read_reactions, read_species
    except ImportError:
        return _blocked("reacnetgenerator", "reacnetgenerator", "optional Python package or semantic readers are not installed", "reacnet")

    target = Path(output_dir).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    _ensure_output_available(target)
    engine_output_dir = target / "reacnet_artifacts"
    if engine_output_dir.exists() and any(engine_output_dir.iterdir()):
        raise FileExistsError("refusing to overwrite existing ReacNetGenerator artifacts")
    engine_output_dir.mkdir(parents=True, exist_ok=True)

    # ReacNetGenerator 1.6.x (the published PyPI API) has no run() convenience
    # wrapper or output_dir argument. Use its stable class interface and direct
    # every generated file, including temporary files, into our derived folder.
    file_paths = {
        "moleculefilename": engine_output_dir / "molecules.moname",
        "atomroutefilename": engine_output_dir / "atoms.route",
        "reactionfilename": engine_output_dir / "reactions.reaction",
        "tablefilename": engine_output_dir / "reactions.table",
        "imagefilename": engine_output_dir / "network.svg",
        "speciesfilename": engine_output_dir / "species.species",
        "resultfilename": engine_output_dir / "report.html",
        "jsonfilename": engine_output_dir / "report.json",
        "reactionabcdfilename": engine_output_dir / "reactions.reactionabcd",
    }
    # The 1.6.x constructor whitelist omits its documented intermediate-file
    # attributes. Set these public instance attributes after construction.
    temporary_paths = {
        "originfilename": engine_output_dir / "origin.tmp",
        "hmmfilename": engine_output_dir / "hmm.tmp",
        "moleculetempfilename": engine_output_dir / "molecules.tmp",
        "moleculetemp2filename": engine_output_dir / "molecules_2.tmp",
    }
    generator = ReacNetGenerator(
        inputfiletype=input_type,
        inputfilename=str(source),
        atomname=list(atom_names),
        runHMM=bool(run_hmm),
        stepinterval=step_interval,
        **{key: str(value) for key, value in file_paths.items()},
    )
    for key, value in temporary_paths.items():
        setattr(generator, key, str(value))
    generator.runanddraw(run=True, draw=False, report=False)
    artifacts = {
        "species": file_paths["speciesfilename"],
        "reaction": file_paths["reactionfilename"],
        "reactionabcd": file_paths["reactionabcdfilename"],
    }

    # The .species and .reaction files are structured time-series/count tables,
    # not line-oriented species/reaction labels. Use the package's maintained readers.
    species_path = _reacnet_artifact_path(artifacts, "species", engine_output_dir, required=True)
    if species_path is None:
        raise OptionalAnalysisError("ReacNetGenerator did not produce a species artifact")
    step_indices, species_counts = read_species(species_path)
    if not isinstance(species_counts, Mapping) or not species_counts:
        raise OptionalAnalysisError("ReacNetGenerator species reader returned no species records")
    steps = _count_values(step_indices, "step indices", non_negative=False)
    species_records: list[dict[str, Any]] = []
    rows: list[list[Any]] = []
    for species_name, raw_counts in species_counts.items():
        counts = _count_values(raw_counts, f"counts for species {species_name}")
        if len(counts) != len(steps):
            raise OptionalAnalysisError(
                f"ReacNetGenerator species series length mismatch for {species_name}"
            )
        species_records.append({
            "species": str(species_name),
            "max_count": max(counts, default=0),
            "total_observations": sum(counts),
            "observed_steps": sum(value > 0 for value in counts),
        })
        for step, count in zip(steps, counts):
            rows.append([
                "species_count", str(species_name), step, "analysis_step",
                count, "molecules", "ReacNetGenerator",
            ])

    reaction_records: list[dict[str, Any]] = []
    reaction_artifacts: dict[str, dict[str, str]] = {}
    for reaction_kind, artifact_key in (("single_reactant", "reaction"),
                                        ("multi_reactant", "reactionabcd")):
        reaction_path = _reacnet_artifact_path(artifacts, artifact_key, engine_output_dir)
        if reaction_path is None:
            continue
        reaction_artifacts[artifact_key] = {
            "path": str(reaction_path), "sha256": _sha256(reaction_path)
        }
        for record in read_reactions(reaction_path):
            if not isinstance(record, Sequence) or len(record) != 3:
                raise OptionalAnalysisError("ReacNetGenerator reaction reader returned an invalid record")
            occurrences, reactant_counter, reaction_text = record
            occurrence_count = _count_values([occurrences], "reaction occurrences")[0]
            if not isinstance(reactant_counter, Mapping):
                raise OptionalAnalysisError("ReacNetGenerator reaction reactant counts are not a mapping")
            reactants = {
                str(name).strip(): _count_values([count], f"reactant count for {name}")[0]
                for name, count in reactant_counter.items()
            }
            reaction = {
                "reaction_type": reaction_kind,
                "reaction": str(reaction_text),
                "occurrences": occurrence_count,
                "reactants": reactants,
            }
            reaction_records.append(reaction)
            rows.append([
                "reaction_path", reaction["reaction"], "", "",
                occurrence_count, "events", "ReacNetGenerator",
            ])
    return _write_outputs(
        target,
        "reacnetgenerator",
        rows,
        {
            "status": "completed",
            "input": {"path": str(source), "sha256": _sha256(source), "format": input_type},
            "artifacts": {
                "species": {"path": str(species_path), "sha256": _sha256(species_path)},
                **reaction_artifacts,
            },
            "atom_names": list(atom_names),
            "parameters": {"run_hmm": bool(run_hmm), "step_interval": step_interval},
            "species": species_records,
            "species_step_indices": steps,
            "reaction_paths": reaction_records,
            "software_version": _version("reacnetgenerator"),
            "producer_provenance": {
                "input_type": input_type,
                "input_path": str(source),
                "atom_names": list(atom_names),
                "run_hmm": bool(run_hmm),
                "step_interval": step_interval,
            },
            "limitations": [
                "Species abundances are the counts reported by ReacNetGenerator at analyzed steps.",
                "Reaction occurrence counts reflect the selected HMM setting and ReacNetGenerator semantics.",
            ],
        },
    )


def _phonopy_yaml_has_force_data(path: Path) -> bool:
    """Stream YAML tokens to detect non-empty embedded force arrays."""
    try:
        import yaml
        from yaml.tokens import (
            BlockEntryToken,
            BlockEndToken,
            BlockSequenceStartToken,
            FlowSequenceEndToken,
            FlowSequenceStartToken,
            KeyToken,
            ScalarToken,
            ValueToken,
        )
    except ImportError as exc:
        raise OptionalAnalysisError("PyYAML is required to validate embedded Phonopy force data") from exc

    pending_key: str | None = None
    expecting_key = False
    expecting_value = False
    active_force_sequence = False
    with path.open("r", encoding="utf-8") as stream:
        try:
            for token in yaml.scan(stream):
                if isinstance(token, KeyToken):
                    pending_key = None
                    expecting_key = True
                    expecting_value = False
                elif expecting_key and isinstance(token, ScalarToken):
                    pending_key = token.value
                    expecting_key = False
                elif isinstance(token, ValueToken) and pending_key in {"force_constants", "forces"}:
                    expecting_value = True
                elif expecting_value:
                    if isinstance(token, (
                        BlockSequenceStartToken, BlockEntryToken, FlowSequenceStartToken
                    )):
                        active_force_sequence = True
                        expecting_value = False
                    elif isinstance(token, ScalarToken):
                        expecting_value = False
                        pending_key = None
                elif active_force_sequence:
                    if isinstance(token, ScalarToken):
                        try:
                            float(token.value)
                        except ValueError:
                            continue
                        return True
                    if isinstance(token, (FlowSequenceEndToken, BlockEndToken)):
                        active_force_sequence = False
        except yaml.YAMLError as exc:
            raise OptionalAnalysisError(f"invalid Phonopy YAML: {path}") from exc
    return False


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
    if not yaml_path.is_file():
        raise OptionalAnalysisError("Phonopy YAML input must be a file")
    force_path = Path(force_sets).expanduser().resolve(strict=True) if force_sets else None
    if force_path is not None and not force_path.is_file():
        raise OptionalAnalysisError("FORCE_SETS input must be a file")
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

    # Phonopy may search the process CWD for FORCE_SETS / FORCE_CONSTANTS
    # when the YAML carries no force data. Require an explicit sidecar path
    # in that case so an unrelated calculation is never consumed.
    if force_path is None and not _phonopy_yaml_has_force_data(yaml_path):
        raise OptionalAnalysisError(
            "Phonopy YAML has no embedded force_constants or displacement forces; "
            "pass force_sets= with the matching FORCE_SETS file"
        )

    target = Path(output_dir).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    _ensure_output_available(target)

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
    # Phonopy 2.x exposes the four arrays as a tuple; 4.x exposes each array
    # directly on the returned result object. Support both documented shapes.
    temperatures_value = getattr(thermal_result, "temperatures", None)
    free_energy_value = getattr(thermal_result, "free_energy", None)
    entropy_value = getattr(thermal_result, "entropy", None)
    heat_capacity_value = getattr(thermal_result, "heat_capacity", None)
    if any(value is None for value in (
        temperatures_value, free_energy_value, entropy_value, heat_capacity_value
    )):
        legacy_values = getattr(thermal_result, "thermal_properties", None)
        if callable(legacy_values):
            legacy_values = legacy_values()
        if not isinstance(legacy_values, (tuple, list)) or len(legacy_values) != 4:
            raise OptionalAnalysisError(
                "Phonopy thermal-property result has neither modern arrays nor the legacy four-array tuple"
            )
        (temperatures_value, free_energy_value,
         entropy_value, heat_capacity_value) = legacy_values
    temperatures = _as_finite_list(temperatures_value, "temperatures")
    free_energy = _as_finite_list(free_energy_value, "free energy")
    entropy = _as_finite_list(entropy_value, "entropy")
    heat_capacity = _as_finite_list(heat_capacity_value, "heat capacity")
    lengths = {len(temperatures), len(free_energy), len(entropy), len(heat_capacity)}
    if len(lengths) != 1 or not temperatures:
        raise OptionalAnalysisError("Phonopy thermal-property arrays are empty or have mismatched lengths")
    zpe = getattr(thermal_result, "zero_point_energy", None)
    zpe_value = float(zpe) if zpe is not None else None
    if zpe_value is not None and not math.isfinite(zpe_value):
        raise OptionalAnalysisError("Phonopy returned non-finite zero-point energy")

    rows: list[list[Any]] = []
    for frequency, value in zip(frequencies, dos):
        rows.append(["phonon_dos", "total_dos", frequency, "THz", value, "states/THz per primitive cell", "Phonopy"])
    for temperature, free, ent, capacity in zip(temperatures, free_energy, entropy, heat_capacity):
        rows.extend([
            ["thermal", "helmholtz_free_energy", temperature, "K", free, "kJ/mol per primitive cell", "Phonopy"],
            ["thermal", "entropy", temperature, "K", ent, "J/K/mol per primitive cell", "Phonopy"],
            ["thermal", "heat_capacity_cv", temperature, "K", capacity, "J/K/mol per primitive cell", "Phonopy"],
        ])
    if zpe_value is not None:
        rows.append(["thermal_scalar", "zero_point_energy", "", "", zpe_value, "kJ/mol per primitive cell", "Phonopy"])
    return _write_outputs(
        target,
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
            "dos": {"frequency_unit": "THz", "density_unit": "states/THz per primitive cell",
                    "point_count": len(frequencies)},
            "thermodynamics": {
                "temperature_unit": "K",
                "molar_basis": "per primitive cell",
                "free_energy_unit": "kJ/mol per primitive cell",
                "entropy_unit": "J/K/mol per primitive cell",
                "heat_capacity_unit": "J/K/mol per primitive cell",
                "zero_point_energy": zpe_value,
                "zero_point_energy_unit": "kJ/mol per primitive cell" if zpe_value is not None else None,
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
