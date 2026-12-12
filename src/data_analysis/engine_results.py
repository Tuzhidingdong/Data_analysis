"""Fail-closed ORCA/LAMMPS result readers and artifact consumer.

The consumer is deliberately independent of CP2K. Engine identity is explicit;
unknown or missing engines are rejected rather than guessed from extensions.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Mapping

SUPPORTED_ENGINES = {"orca", "lammps"}
_SHA256 = re.compile(r"^[0-9a-f]{64}$", re.I)
_NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][-+]?\d+)?"
_ORCA_ENERGY = re.compile(rf"FINAL SINGLE POINT ENERGY\s+({_NUMBER})", re.I)
_ORCA_FREQ = re.compile(rf"(?<![A-Za-z0-9_])({_NUMBER})\s+cm\*\*-1", re.I)
_ORCA_OPTIMIZATION_CYCLE = re.compile(
    r"^\s*\**\s*GEOMETRY OPTIMIZATION CYCLE\s+\d+\s*\**\s*$", re.I
)
_ORCA_OPTIMIZATION_CONVERGED = re.compile(
    r"^\s*\**\s*THE OPTIMIZATION HAS CONVERGED\s*\**\s*$", re.I
)
_LAMMPS_ROW = re.compile(r"^\s*(\d+)\s+(.+?)\s*$")


class EngineResultError(ValueError):
    """Invalid or unsupported engine result."""


def _number(value: str) -> float:
    result = float(value.replace("D", "E").replace("d", "e"))
    if not math.isfinite(result):
        raise EngineResultError("non-finite numeric value")
    return result


def _load_summary(summary: str | Path | Mapping[str, Any] | None) -> dict[str, Any]:
    if summary is None:
        return {}
    if isinstance(summary, Mapping):
        return dict(summary)
    payload = json.loads(Path(summary).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise EngineResultError("structured summary must be a JSON object")
    return payload


def _sha_metadata(summary: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and preserve build/potential provenance without inventing hashes."""
    result: dict[str, Any] = {}
    for key in ("compile_packages", "potential_files"):
        values = summary.get(key, [])
        if values is None:
            values = []
        if not isinstance(values, list):
            raise EngineResultError(f"{key} must be a list")
        checked = []
        for item in values:
            if not isinstance(item, Mapping):
                raise EngineResultError(f"{key} entries must be objects")
            record = dict(item)
            digest = record.get("sha256")
            if digest is not None and not _SHA256.fullmatch(str(digest)):
                raise EngineResultError(f"{key} contains an invalid SHA-256")
            checked.append(record)
        result[key] = checked
    return result


def _has_orca_frequency_section(lines: list[str]) -> bool:
    """Only accept ORCA's standalone frequency-section title, not prose matches."""
    return any(line.strip().upper() == "VIBRATIONAL FREQUENCIES" for line in lines)


def parse_orca_output(path: str | Path, summary: Mapping[str, Any] | None = None) -> dict[str, Any]:
    source = Path(path)
    text = source.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    metadata = dict(summary or {})
    energies = [(i + 1, _number(m.group(1))) for i, line in enumerate(lines)
                if (m := _ORCA_ENERGY.search(line))]
    frequencies = [(i + 1, _number(m.group(1))) for i, line in enumerate(lines)
                   if (m := _ORCA_FREQ.search(line))]

    # The producer's task_type is authoritative when it explicitly describes a
    # static single-point job. This prevents citation/banner prose from
    # overriding the requested computational stage.
    declared_task = str(metadata.get("task_type", "")).strip().upper().replace(" ", "")
    task_aliases = {
        "STATIC_SINGLE_POINT": ["single_point"],
        "SP": ["single_point"],
        "SINGLE_POINT": ["single_point"],
        "OPT": ["geometry_optimization"],
        "OPTIMIZATION": ["geometry_optimization"],
        "GEOMETRY_OPTIMIZATION": ["geometry_optimization"],
        "FREQ": ["frequency"],
        "FREQUENCY": ["frequency"],
        "OPT+FREQ": ["geometry_optimization", "frequency"],
        "OPT_FREQ": ["geometry_optimization", "frequency"],
        "OPT/FREQ": ["geometry_optimization", "frequency"],
    }
    terminated = any("ORCA TERMINATED NORMALLY" in line.upper() for line in lines)
    optimization_converged = any(
        _ORCA_OPTIMIZATION_CONVERGED.fullmatch(line) for line in lines
    )

    # A recognized producer task_type is authoritative. This covers incomplete
    # FREQ logs with no frequency lines and prevents banner/prose strings from
    # changing a declared SP stage.
    if declared_task in task_aliases:
        task_markers = list(task_aliases[declared_task])
    else:
        optimization_cycle_seen = any(
            _ORCA_OPTIMIZATION_CYCLE.fullmatch(line) for line in lines
        )
        frequency_section_seen = _has_orca_frequency_section(lines)
        task_markers = []
        if optimization_cycle_seen or optimization_converged:
            task_markers.append("geometry_optimization")
        if frequency_section_seen:
            task_markers.append("frequency")
        if not task_markers and energies:
            task_markers.append("single_point")

    converged = (
        optimization_converged
        if "geometry_optimization" in task_markers
        else terminated
    )

    result = {
        "engine_name": "orca",
        "task_types": sorted(set(task_markers)),
        "converged": converged,
        "terminated_normally": terminated,
        "total_energy_hartree": energies[-1][1] if energies else None,
        "energy_records": [{"line": line, "energy_hartree": value} for line, value in energies],
        "frequencies_cm-1": [value for _, value in frequencies],
        "frequency_records": [{"line": line, "frequency_cm-1": value} for line, value in frequencies],
        "imaginary_frequency_count": sum(value < 0 for _, value in frequencies),
        "imaginary_frequency_check": (
            "imaginary_frequencies_present" if any(value < 0 for _, value in frequencies)
            else "no_imaginary_frequencies_observed" if frequencies else "not_available"
        ),
        "source": {"path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()},
    }
    if summary:
        result["structured_summary"] = dict(summary)
        # Preserve producer-provided thermo quantities and task metadata verbatim.
        for key in ("task_type", "thermochemistry", "convergence", "frequencies",
                    "total_energy_hartree", "engine_version", "producer_provenance"):
            if key in summary:
                result.setdefault("producer_fields", {})[key] = summary[key]
    return result


def parse_lammps_log(path: str | Path, summary: Mapping[str, Any] | None = None) -> dict[str, Any]:
    source = Path(path)
    lines = source.read_text(encoding="utf-8", errors="replace").splitlines()
    header: list[str] | None = None
    rows: list[dict[str, float]] = []
    for line in lines:
        fields = line.split()
        if fields and fields[0] == "Step" and len(fields) > 1:
            header = fields
            continue
        if header:
            if len(fields) == len(header) and fields[0].lstrip("+-").isdigit():
                try:
                    row = {name: _number(value) for name, value in zip(header, fields)}
                except EngineResultError:
                    header = None
                    continue
                rows.append(row)
            elif fields and fields[0] in {"Loop", "WARNING:", "ERROR:"}:
                header = None
    if not rows:
        raise EngineResultError("no complete LAMMPS thermo rows found")
    columns = {name: [row[name] for row in rows] for name in rows[0]}
    def stats(name: str) -> dict[str, float] | None:
        values = columns.get(name)
        if not values:
            return None
        return {"initial": values[0], "final": values[-1], "minimum": min(values),
                "maximum": max(values), "mean": sum(values) / len(values)}
    meta = dict(summary or {})
    provenance = _sha_metadata(meta)
    result = {
        "engine_name": "lammps",
        "ensemble": meta.get("ensemble"),
        "step_count": len(rows),
        "step_start": int(rows[0]["Step"]),
        "step_end": int(rows[-1]["Step"]),
        "thermo_columns": list(columns),
        "thermo": columns,
        "statistics": {key: stats(key) for key in ("Temp", "Press", "PotEng", "TotEng", "Etot")},
        "rdf_artifacts": meta.get("rdf_artifacts", []),
        "msd_artifacts": meta.get("msd_artifacts", []),
        "provenance": provenance,
        "source": {"path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()},
    }
    for key in ("engine_version", "units", "atom_style", "timestep", "convergence"):
        if key in meta:
            result[key] = meta[key]
    return result


def parse_engine_result(
    engine_name: str,
    output_path: str | Path,
    summary: str | Path | Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Dispatch only on explicit engine_name; never infer or fall back to CP2K."""
    if not isinstance(engine_name, str) or engine_name.strip().lower() not in SUPPORTED_ENGINES:
        raise EngineResultError(f"unsupported engine_name: {engine_name!r}")
    engine = engine_name.strip().lower()
    metadata = _load_summary(summary)
    declared_engine = metadata.get("engine_name")
    if declared_engine is not None and str(declared_engine).strip().lower() != engine:
        raise EngineResultError(
            f"summary engine_name {declared_engine!r} conflicts with requested engine_name {engine!r}"
        )
    if engine == "orca":
        return parse_orca_output(output_path, metadata)
    return parse_lammps_log(output_path, metadata)


def consume_engine_artifacts(
    engine_name: str,
    output_path: str | Path,
    output_dir: str | Path,
    summary: str | Path | Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Write a normalized JSON report and tabular CSV artifact without overwriting."""
    result = parse_engine_result(engine_name, output_path, summary)
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    stem = engine_name.lower()
    json_path, csv_path = target / f"{stem}_analysis.json", target / f"{stem}_analysis.csv"
    if json_path.exists() or csv_path.exists():
        raise FileExistsError("refusing to overwrite an existing engine analysis artifact")
    json_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        if stem == "orca":
            writer.writerow(["record_type", "line", "value", "unit"])
            for item in result["energy_records"]:
                writer.writerow(["total_energy", item["line"], item["energy_hartree"], "hartree"])
            for item in result["frequency_records"]:
                writer.writerow(["frequency", item["line"], item["frequency_cm-1"], "cm-1"])
        else:
            writer.writerow(["Step", *result["thermo_columns"][1:]])
            for index, step in enumerate(result["thermo"]["Step"]):
                writer.writerow([int(step), *[result["thermo"][key][index]
                                               for key in result["thermo_columns"][1:]]])
    return {"status": "parsed", "engine_name": stem, "report_json": str(json_path),
            "analysis_csv": str(csv_path), "summary": result}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine-name", required=True, choices=("orca", "lammps"))
    parser.add_argument("--output", required=True, type=Path, help="ORCA .out or LAMMPS log.lammps")
    parser.add_argument("--summary", type=Path, help="producer structured summary JSON")
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        consume_engine_artifacts(args.engine_name, args.output, args.output_dir, args.summary)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
