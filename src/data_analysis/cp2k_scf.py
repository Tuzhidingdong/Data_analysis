"""CP2K .out SCF reader and registered convergence-plot operation."""
from __future__ import annotations

import importlib.metadata
import json
import math
import re
from pathlib import Path
from typing import Any

PARSER_VERSION = "1.0.0"
_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][+-]?\d+)?"
_NUM_RE = re.compile(rf"^{_NUM}$")
_ENERGY_START = re.compile(r"^\s*ENERGY\|\s*Total\s+FORCE_EVAL\b", re.I)
_ENERGY = re.compile(
    rf"^\s*ENERGY\|\s*Total\s+FORCE_EVAL\b(?P<label>.*?)"
    rf"(?:\[(?P<unit>[^\]]+)\])?(?:\s*:)?\s*(?P<value>{_NUM})(?:\s|$)", re.I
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
                unit_value = match.group("unit")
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
        last_by_series: dict[int, float] = {}
        for item in segment["iterations"]:
            item["energy_unit"] = segment["energy_unit"]
            energy = item["total_energy"]
            series = int(item["series_index"])
            if energy is not None:
                if item["energy_change"] is None and series in last_by_series:
                    item["energy_change"] = energy - last_by_series[series]
                    item["energy_change_source"] = "difference_of_consecutive_scf_table_energies"
                last_by_series[series] = energy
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


def plot_scf_convergence(
    *, project_root: str | Path, source_artifact_id: str, dpi: int = 180
) -> dict[str, Any]:
    """Plot verified registered source Artifact data, then register derived records and figures."""
    from .artifact_store import (
        load_artifact_record, register_derived_artifact, resolve_artifact_path,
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
        return {"status": "parse_failed", "reader_result": parsed, "error": parsed.get("error")}

    groups: dict[str, list[dict[str, Any]]] = {}
    skipped: list[str] = []
    for segment in parsed["data"]["scf_segments"]:
        unit = segment.get("energy_unit")
        count = sum(
            1 for item in segment["iterations"]
            if item.get("total_energy") is not None and item.get("energy_unit")
        )
        if isinstance(unit, str) and unit and count >= 2:
            groups.setdefault(unit, []).append(segment)
        else:
            skipped.append(segment["segment_id"])
    if not groups:
        return {
            "status": "insufficient_data", "source_artifact_id": source_artifact_id,
            "source_sha256": source["sha256"], "skipped_segments": skipped,
            "missing_fields": parsed["data"]["missing_fields"],
            "warnings": ["No SCF segment has at least two iteration energies and an explicit energy unit; no plot was generated."],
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
    if target.exists():
        return {"status": "output_conflict", "error": f"refusing to overwrite {target}"}
    target.mkdir(parents=True, exist_ok=False)

    try:
        plots = []
        for unit, segments_for_unit in sorted(groups.items()):
            slug = re.sub(r"[^a-z0-9]+", "_", unit.casefold()).strip("_") or "unit"
            image_path = target / f"scf_convergence_{slug}.png"
            fig, (energy_ax, change_ax) = plt.subplots(2, 1, figsize=(8.4, 7.2), constrained_layout=True)
            plotted = []
            for segment in segments_for_unit:
                series_ids = sorted({int(item["series_index"]) for item in segment["iterations"]})
                for series_id in series_ids:
                    rows = [
                        item for item in segment["iterations"]
                        if int(item["series_index"]) == series_id
                        and item.get("total_energy") is not None
                    ]
                    if len(rows) < 2:
                        continue
                    x = [int(item["iteration"]) for item in rows]
                    y = [float(item["total_energy"]) for item in rows]
                    label = segment["segment_id"] + (f" / series {series_id}" if len(series_ids) > 1 else "")
                    energy_ax.plot(x, y, marker="o", label=label)
                    deltas = [item for item in rows if item.get("energy_change") is not None]
                    if deltas:
                        change_ax.plot(
                            [int(item["iteration"]) for item in deltas],
                            [float(item["energy_change"]) for item in deltas],
                            marker="o", label=label,
                        )
                    plotted.append({
                        "segment_id": segment["segment_id"], "series_index": series_id,
                        "source_line_numbers": [int(item["source_line_number"]) for item in rows],
                    })
            energy_ax.set(title="CP2K SCF total energy", xlabel="SCF iteration", ylabel=f"SCF table total energy [{unit}]")
            energy_ax.grid(True, alpha=0.3)
            energy_ax.legend(loc="best", fontsize="small")
            change_ax.set(title="SCF energy change", xlabel="SCF iteration", ylabel=f"Energy change [{unit}]")
            change_ax.grid(True, alpha=0.3)
            if change_ax.lines:
                change_ax.legend(loc="best", fontsize="small")
            else:
                change_ax.text(0.5, 0.5, "No energy-change values available", ha="center", va="center", transform=change_ax.transAxes)
            fig.savefig(image_path, dpi=dpi, format="png")
            plt.close(fig)
            plots.append({
                "path": image_path, "relative_path": image_path.relative_to(root).as_posix(),
                "energy_unit": unit, "segments": plotted,
            })

        payload = {
            "schema_version": "1.0.0", "operation_id": "dft.scf.convergence.plot",
            "operation_version": "1.0.0", "source_artifact_id": source_artifact_id,
            "source_sha256": source_sha, "source_locator": {
                "relative_path": source.get("stored_relative_path") or source.get("relative_path"),
                "original_name": source.get("original_name"),
            },
            "parser": {"parser_id": parsed["reader_id"], "parser_version": parsed["reader_version"]},
            "parameters": {"dpi": dpi}, "scf_segments": parsed["data"]["scf_segments"],
            "force_eval_energies": parsed["data"]["force_eval_energies"],
            "missing_fields": parsed["data"]["missing_fields"], "warnings": parsed["warnings"],
            "limitations": parsed["data"]["limitations"],
            "plots": [{k: v for k, v in item.items() if k != "path"} for item in plots],
        }
        records_path = target / "scf_records.json"
        records_path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        provenance = {
            "operation_id": "dft.scf.convergence.plot", "operation_version": "1.0.0",
            "source_artifact_id": source_artifact_id, "source_sha256": source_sha,
            "parser_id": parsed["reader_id"], "parser_version": parsed["reader_version"],
            "source_locators": [
                {
                    "segment_id": segment["segment_id"],
                    "iteration_line_numbers": [item["source_line_number"] for item in segment["iterations"]],
                    "energy_line_numbers": [item["source_line_number"] for item in segment["force_eval_energies"]],
                } for segment in parsed["data"]["scf_segments"]
            ],
            "parameters": {"dpi": dpi},
        }
        derived = [register_derived_artifact(
            root, records_path, source_artifact_ids=[source_artifact_id], format_id="json_records",
            parser_id="stdlib-cp2k-out", parser_version=PARSER_VERSION, parse_status="parsed",
            parse_assurance="structurally_validated", quality_status="not_assessed",
            analysis_eligibility="not_assessed", use_status="undecided",
            provenance=provenance, warnings=parsed["warnings"], limitations=parsed["data"]["limitations"],
        )]
        for plot in plots:
            derived.append(register_derived_artifact(
                root, plot["path"], source_artifact_ids=[source_artifact_id], format_id="png_image",
                parser_id="data_analysis.cp2k_scf_convergence", parser_version="1.0.0",
                parse_status="not_attempted", parse_assurance="not_applicable",
                quality_status="not_assessed", analysis_eligibility="not_assessed",
                use_status="undecided", provenance={**provenance, "energy_unit": plot["energy_unit"]},
                warnings=parsed["warnings"], limitations=["Diagnostic plot; scientific QC is not assessed."],
            ))
        run = create_dft_analysis_run(
            operation_id="dft.scf.convergence.plot", operation_version="1.0.0",
            input_artifacts=[{
                "artifact_id": source_artifact_id, "sha256": source_sha,
                "role": source.get("role") or "input", "format_id": source.get("format_id"),
                "source_locator": payload["source_locator"],
            }],
            output_artifacts=[{
                key: item[key] for key in ("artifact_id", "sha256", "role", "format_id", "source_locator")
            } for item in derived],
            parameters={"dpi": dpi, "source_artifact_id": source_artifact_id},
            software={"Data_analysis": "0.3.0", "CP2K_output_parser": PARSER_VERSION, "matplotlib": matplotlib_version},
            parser_id="stdlib-cp2k-out", parser_version=PARSER_VERSION,
            units={"total_energy": ", ".join(sorted(groups))},
            warnings=parsed["warnings"], qc_status="not_assessed", source_locators=provenance["source_locators"],
        )
        run_path = persist_dft_analysis_run(str(root), run)
        return {
            "status": "completed", "operation_id": "dft.scf.convergence.plot",
            "operation_version": "1.0.0", "source_artifact_id": source_artifact_id,
            "source_sha256": source_sha, "scf_segment_count": len(parsed["data"]["scf_segments"]),
            "skipped_segments": skipped, "derived_artifacts": derived,
            "analysis_run_path": str(run_path), "warnings": parsed["warnings"],
            "quality_status": "not_assessed", "limitations": parsed["data"]["limitations"],
        }
    except Exception:
        for item in target.iterdir():
            if item.is_file():
                item.unlink()
        raise
