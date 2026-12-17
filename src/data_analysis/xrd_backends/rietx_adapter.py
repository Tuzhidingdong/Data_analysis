"""Isolated optional rietx adapter for powder-profile refinement.

The main package remains Python 3.10 compatible. rietx is imported lazily and
may instead run in a separately provisioned Python 3.11+ interpreter.
"""
from __future__ import annotations

import csv
import hashlib
import importlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .protocols import build_blocked_result

BLOCKED_EXTRA = "xrd-rietx"
_PROFILE_COLUMNS = ("two_theta_deg", "y_obs", "y_calc", "y_bkg", "y_diff")
_PROCESS_ISOLATION_LOCK = threading.RLock()


def blocked_result(reason: str) -> dict[str, str]:
    """Return the shared machine-readable BLOCKED payload for rietx."""
    return build_blocked_result("rietx", "rietx", BLOCKED_EXTRA, reason)


def _check_empty_output(output_dir: str | Path) -> tuple[Path, Path]:
    """Read-only output preflight; no directory is created here."""
    target = Path(output_dir).expanduser().resolve()
    if target.exists():
        if not target.is_dir():
            raise NotADirectoryError(f"XRD output path is not a directory: {target}")
        if any(target.iterdir()):
            raise FileExistsError(f"refusing to overwrite non-empty output directory: {target}")
    return target, target / "rietx_work"


def _normalise_phases(phases: Any) -> list[dict[str, str]]:
    if isinstance(phases, (str, Path, Mapping)):
        phases = [phases]
    if not isinstance(phases, Sequence) or not phases:
        raise ValueError("at least one CIF phase is required")

    normalized: list[dict[str, str]] = []
    for index, item in enumerate(phases):
        if isinstance(item, Mapping):
            raw_path = item.get("cif_path") or item.get("path")
            raw_name = item.get("phase_name") or item.get("name")
        else:
            raw_path = item
            raw_name = None
        if raw_path is None:
            raise ValueError(f"phase {index} must provide cif_path")
        cif_path = Path(str(raw_path)).expanduser().resolve(strict=True)
        if not cif_path.is_file() or cif_path.suffix.lower() not in {".cif", ".mcif"}:
            raise ValueError(f"phase {index} must reference an existing CIF or magCIF file")
        phase_name = str(raw_name or cif_path.stem).strip()
        if (
            not phase_name
            or Path(phase_name).name != phase_name
            or phase_name in {".", ".."}
            or "/" in phase_name
            or "\\" in phase_name
        ):
            raise ValueError("phase_name must be a non-empty label without path separators")
        normalized.append({"phase_name": phase_name, "cif_path": str(cif_path)})

    names = [item["phase_name"].casefold() for item in normalized]
    if len(names) != len(set(names)):
        raise ValueError("phase_name values must be unique (case-insensitive)")
    return normalized


def _validate_request(request: Mapping[str, Any]) -> dict[str, Any]:
    """Validate all user-owned inputs before probing or importing rietx."""
    if not isinstance(request, Mapping):
        raise TypeError("request must be a mapping")

    if "wavelength_angstrom" not in request or request.get("wavelength_angstrom") is None:
        raise ValueError("wavelength_angstrom must be explicitly supplied")
    try:
        wavelength = float(request["wavelength_angstrom"])
    except (TypeError, ValueError) as exc:
        raise ValueError("wavelength_angstrom must be a finite positive number") from exc
    if not math.isfinite(wavelength) or wavelength <= 0:
        raise ValueError("wavelength_angstrom must be a finite positive number")

    if "geometry" not in request or request.get("geometry") is None:
        raise ValueError("geometry must be explicitly supplied")
    geometry = str(request["geometry"]).strip().lower().replace("-", "_").replace(" ", "_")
    geometry_map = {
        "bragg_brentano": "bragg_brentano",
        "debye_scherrer": "debye_scherrer",
        "transmission": "flat_plate_transmission",
        "flat_plate_transmission": "flat_plate_transmission",
    }
    if geometry not in geometry_map:
        raise ValueError(
            "geometry must be bragg_brentano, debye_scherrer, or transmission"
        )

    goniometer_radius = request.get("goniometer_radius_mm")
    if geometry_map[geometry] == "bragg_brentano":
        if goniometer_radius is None:
            raise ValueError(
                "goniometer_radius_mm must be explicitly supplied for bragg_brentano geometry"
            )
        goniometer_radius = _finite_number(
            goniometer_radius, "goniometer_radius_mm"
        )
        if goniometer_radius <= 0:
            raise ValueError("goniometer_radius_mm must be finite and positive")
    elif goniometer_radius is not None:
        raise ValueError("goniometer_radius_mm is only valid for bragg_brentano geometry")

    profile_raw = request.get("observed_profile_path") or request.get("pattern_path")
    if profile_raw is None:
        raise ValueError("observed_profile_path is required")
    profile_path = Path(str(profile_raw)).expanduser().resolve(strict=True)
    if not profile_path.is_file():
        raise ValueError("observed_profile_path must reference an existing regular file")

    phases = _normalise_phases(request.get("phases"))
    method = str(request.get("method", request.get("mode", "rietveld"))).strip().lower()
    if method not in {"rietveld", "lebail", "pawley"}:
        raise ValueError("method must be rietveld, lebail, or pawley")

    plan = request.get("plan", "mccusker_default")
    if not isinstance(plan, str) or not plan.strip():
        raise ValueError("plan must be a non-empty rietx plan name")

    limits = request.get("two_theta_limits")
    if limits is not None:
        if not isinstance(limits, Sequence) or isinstance(limits, (str, bytes)) or len(limits) != 2:
            raise ValueError("two_theta_limits must contain two finite increasing values")
        try:
            lower, upper = (float(value) for value in limits)
        except (TypeError, ValueError) as exc:
            raise ValueError("two_theta_limits must contain two finite increasing values") from exc
        if not (math.isfinite(lower) and math.isfinite(upper) and lower < upper):
            raise ValueError("two_theta_limits must contain two finite increasing values")
        limits = [lower, upper]

    return {
        **dict(request),
        "observed_profile_path": str(profile_path),
        "phases": phases,
        "wavelength_angstrom": wavelength,
        "geometry": geometry_map[geometry],
        "method": method,
        "plan": plan.strip(),
        "two_theta_limits": limits,
    }


def _probe_current_interpreter() -> tuple[bool, str]:
    if sys.version_info < (3, 11):
        return False, (
            f"rietx requires Python >= 3.11; current interpreter is "
            f"{sys.version_info[0]}.{sys.version_info[1]}"
        )
    # Probe in a short-lived process so importing a working rietx installation
    # cannot write bytecode or cache files into the application's environment.
    return _probe_external_interpreter(sys.executable)


def _resolve_executable(raw: str | Path) -> str:
    candidate = Path(raw).expanduser()
    if candidate.is_absolute() or candidate.parent != Path("."):
        resolved = candidate.resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"configured rietx_python does not exist: {candidate}")
        return str(resolved)
    return shutil.which(str(raw)) or str(raw)


def _probe_external_interpreter(executable: str) -> tuple[bool, str]:
    probe_code = (
        "import importlib, json, sys; "
        "payload={'version': list(sys.version_info[:3]), 'rietx_available': False, 'error': None}; "
        "\nif sys.version_info < (3, 11):\n payload['error']='Python >= 3.11 is required'"
        "\nelse:\n try:\n  importlib.import_module('rietx'); payload['rietx_available']=True"
        "\n except Exception as exc:\n  payload['error']=str(exc)"
        "\nprint(json.dumps(payload))"
    )
    try:
        completed = subprocess.run(
            [executable, "-c", probe_code],
            capture_output=True,
            text=True,
            cwd=Path.cwd(),
            check=False,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
    except OSError as exc:
        return False, f"cannot probe configured rietx_python: {exc}"
    if completed.returncode != 0:
        detail = completed.stderr.strip() or "interpreter probe failed"
        return False, detail
    try:
        payload = json.loads(completed.stdout.strip().splitlines()[-1])
        version = tuple(int(part) for part in payload["version"][:3])
    except (ValueError, IndexError, KeyError, TypeError) as exc:
        return False, f"configured rietx_python returned an invalid probe response: {exc}"
    if version < (3, 11, 0):
        return False, (
            f"rietx requires Python >= 3.11; configured interpreter is "
            f"{'.'.join(str(part) for part in version)}"
        )
    if not payload.get("rietx_available"):
        return False, (
            "rietx is not importable in configured rietx_python: "
            f"{payload.get('error') or 'module import failed'}"
        )
    return True, ""


def _finite_number(value: Any, name: str, *, allow_none: bool = False) -> float | None:
    if value is None and allow_none:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _finite_array(values: Any, name: str) -> list[float]:
    if values is None:
        raise ValueError(f"rietx result is missing {name}")
    try:
        result = [_finite_number(value, name) for value in values]
    except TypeError as exc:
        raise ValueError(f"rietx result {name} must be a numeric sequence") from exc
    return [float(value) for value in result]


def _model_field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _phase_cell(phase: Any) -> list[float]:
    cell = _model_field(phase, "cell")
    lengths_angles = getattr(cell, "lengths_angles", None)
    if callable(lengths_angles):
        values = lengths_angles()
    elif isinstance(cell, Sequence) and not isinstance(cell, (str, bytes)):
        values = list(cell)
    elif isinstance(cell, Sequence) and not isinstance(cell, (str, bytes)):
        values = list(cell)
    else:
        values = [
            _model_field(cell, name)
            for name in ("a", "b", "c", "alpha", "beta", "gamma")
        ]
        values = [
            _model_field(value, "value", value)
            for value in values
        ]
    if values is None or len(values) != 6:
        raise ValueError("rietx fitted phase did not expose six unit-cell parameters")
    return [float(_finite_number(value, "cell parameter")) for value in values]


def _diagnostic_rows(values: Any) -> list[dict[str, Any]]:
    if values is None:
        return []
    if isinstance(values, Mapping):
        values = values.get("findings", values.get("diagnostics", []))
    rows: list[dict[str, Any]] = []
    for item in values:
        rows.append({
            "severity": str(_model_field(item, "level", _model_field(item, "severity", "info"))),
            "code": str(_model_field(item, "code", "UNKNOWN")),
            "message": str(_model_field(item, "message", "")),
            "where": list(_model_field(item, "where", []) or []),
            "suggestion": _model_field(item, "suggestion"),
        })
    return rows


def _run_rietx_api(request: Mapping[str, Any], work_dir: Path) -> dict[str, Any]:
    """Run rietx using its public Python API; called in the selected runtime."""
    rx = importlib.import_module("rietx")
    data = rx.read_pattern(request["observed_profile_path"])
    if _model_field(data, "two_theta") is None:
        raise ValueError("rietx refinement adapter requires a two-theta powder pattern")

    phases = []
    for record in request["phases"]:
        loaded = rx.Structure.from_cif(
            record["cif_path"], phase_name=record["phase_name"]
        )
        phases.extend(list(loaded.phases))
    structure = rx.Structure(phases=phases)

    source = rx.Source(lines=[rx.EmissionLine(wavelength=request["wavelength_angstrom"])])
    geometry_kwargs: dict[str, Any] = {"kind": request["geometry"]}
    if request.get("goniometer_radius_mm") is not None:
        geometry_kwargs["goniometer_radius_mm"] = request["goniometer_radius_mm"]
    geometry = rx.Geometry(**geometry_kwargs)
    instrument = rx.Instrument(source=source, geometry=geometry)
    history_path = work_dir / "rietx_history.jsonl"
    refinement = rx.Refinement(
        structure, instrument, backend="numpy", solver="lm", history=str(history_path)
    )
    result = refinement.fit(
        data,
        mode=request["method"],
        plan=request["plan"],
        two_theta_limits=tuple(request["two_theta_limits"])
        if request["two_theta_limits"] is not None else None,
    )

    statistics = _model_field(result, "statistics")
    stats = {
        "rwp_fraction": _finite_number(_model_field(statistics, "rwp"), "statistics.rwp"),
        "rp_fraction": _finite_number(_model_field(statistics, "rp"), "statistics.rp"),
        "rexp_fraction": _finite_number(_model_field(statistics, "rexp"), "statistics.rexp"),
        "chi2": _finite_number(_model_field(statistics, "chi2"), "statistics.chi2"),
        "gof": _finite_number(_model_field(statistics, "gof"), "statistics.gof"),
        "n_points": int(_model_field(statistics, "n_points", 0)),
        "n_free_parameters": int(_model_field(statistics, "n_free_parameters", 0)),
    }

    qpa_object = _model_field(result, "qpa")
    qpa_by_name = {}
    if qpa_object is not None:
        for quantity in (_model_field(qpa_object, "phases", []) or []):
            qpa_by_name[str(_model_field(quantity, "name"))] = quantity

    fitted_structure = _model_field(refinement, "fitted_structure", structure)
    phase_rows = []
    for phase in _model_field(fitted_structure, "phases", []) or []:
        phase_name = str(_model_field(phase, "name"))
        quantity = qpa_by_name.get(phase_name)
        weight_fraction = (
            None if quantity is None
            else _finite_number(_model_field(quantity, "weight_fraction"), "qpa.weight_fraction", allow_none=True)
        )
        phase_rows.append({
            "phase_name": phase_name,
            "cell": _phase_cell(phase),
            "weight_fraction": weight_fraction,
            "weight_percent": None if weight_fraction is None else weight_fraction * 100.0,
            "weight_fraction_esd": (
                None if quantity is None else _finite_number(
                    _model_field(quantity, "weight_fraction_stderr"),
                    "qpa.weight_fraction_stderr",
                    allow_none=True,
                )
            ),
            "space_group": _model_field(phase, "space_group"),
        })

    profile = {
        "two_theta_deg": _finite_array(_model_field(result, "two_theta"), "two_theta"),
        "y_obs": _finite_array(_model_field(result, "y_obs"), "y_obs"),
        "y_calc": _finite_array(_model_field(result, "y_calc"), "y_calc"),
        "y_bkg": _finite_array(_model_field(result, "y_background"), "y_background"),
    }
    profile["y_diff"] = [
        observed - calculated for observed, calculated in zip(profile["y_obs"], profile["y_calc"])
    ]

    cif_path = work_dir / "refined_structure.cif"
    fitted_instrument = _model_field(refinement, "fitted_instrument", instrument)
    rx.write_refinement_cif(
        result, fitted_structure, fitted_instrument, str(cif_path), pattern=data
    )

    return {
        "engine_status": str(_model_field(result, "status", "unknown")),
        "method": request["method"],
        "statistics": stats,
        "stages": [
            {
                "name": str(_model_field(stage, "name", "")),
                "status": str(_model_field(stage, "status", "")),
                "n_iterations": int(_model_field(stage, "n_iterations", 0)),
                "rwp_fraction": _finite_number(
                    _model_field(stage, "rwp"), "stage.rwp", allow_none=True
                ),
            }
            for stage in (_model_field(result, "stages", []) or [])
        ],
        "phases": phase_rows,
        "diagnostics": _diagnostic_rows(_model_field(result, "diagnostics", [])),
        "profile": profile,
        "refined_structure_cif_path": str(cif_path),
        "history_path": str(history_path),
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_outputs(
    raw_result: Mapping[str, Any],
    request: Mapping[str, Any],
    output_dir: Path,
    work_dir: Path,
) -> dict[str, Any]:
    profile_raw = raw_result.get("profile", raw_result)
    arrays = {
        "two_theta_deg": _finite_array(
            profile_raw.get("two_theta_deg", profile_raw.get("two_theta")), "two_theta_deg"
        ),
        "y_obs": _finite_array(profile_raw.get("y_obs"), "y_obs"),
        "y_calc": _finite_array(profile_raw.get("y_calc"), "y_calc"),
        "y_bkg": _finite_array(
            profile_raw.get("y_bkg", profile_raw.get("y_background")), "y_bkg"
        ),
    }
    arrays["y_diff"] = _finite_array(
        profile_raw.get("y_diff", [
            obs - calc for obs, calc in zip(arrays["y_obs"], arrays["y_calc"])
        ]),
        "y_diff",
    )
    lengths = {len(values) for values in arrays.values()}
    if len(lengths) != 1 or not next(iter(lengths), 0):
        raise ValueError("rietx profile arrays must be non-empty and have equal lengths")

    profile_path = work_dir / "calculated_profile.csv"
    with profile_path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(_PROFILE_COLUMNS)
        writer.writerows(zip(*(arrays[key] for key in _PROFILE_COLUMNS)))

    refined_cif_raw = raw_result.get("refined_structure_cif_path")
    if refined_cif_raw is not None:
        refined_cif = Path(str(refined_cif_raw)).expanduser().resolve(strict=True)
        if not refined_cif.is_file() or not refined_cif.is_relative_to(work_dir):
            raise ValueError("rietx refined CIF must be a regular file under rietx_work")
    else:
        cif_text = raw_result.get("refined_structure_cif")
        refined_cif = None
        if cif_text is not None:
            refined_cif = work_dir / "refined_structure.cif"
            with refined_cif.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(str(cif_text))
                if not str(cif_text).endswith("\n"):
                    stream.write("\n")

    statistics = dict(raw_result.get("statistics") or {})
    rwp_fraction = statistics.get("rwp_fraction")
    if rwp_fraction is not None:
        rwp_fraction = _finite_number(rwp_fraction, "statistics.rwp_fraction")
    gof = statistics.get("gof")
    if gof is not None:
        gof = _finite_number(gof, "statistics.gof")
    phase_rows = []
    for phase in raw_result.get("phases", []) or []:
        name = str(phase.get("phase_name") or phase.get("name") or "").strip()
        if not name:
            raise ValueError("each rietx phase result must include phase_name")
        cell = phase.get("cell")
        if cell is not None:
            if len(cell) != 6:
                raise ValueError(f"phase {name!r} cell must contain six values")
            cell = [float(_finite_number(value, f"{name}.cell")) for value in cell]
        weight_percent = phase.get("weight_percent")
        weight_fraction = phase.get("weight_fraction")
        if weight_percent is not None:
            weight_percent = _finite_number(weight_percent, f"{name}.weight_percent")
        elif weight_fraction is not None:
            weight_fraction = _finite_number(weight_fraction, f"{name}.weight_fraction")
            weight_percent = weight_fraction * 100.0
        phase_rows.append({
            "phase_name": name,
            "cell": cell,
            "weight_fraction": weight_fraction,
            "weight_percent": weight_percent,
            "weight_fraction_esd": _finite_number(
                phase.get("weight_fraction_esd"),
                f"{name}.weight_fraction_esd",
                allow_none=True,
            ),
            "space_group": phase.get("space_group"),
        })

    diagnostics = _diagnostic_rows(raw_result.get("diagnostics", []))
    warning_count = sum(
        1 for item in diagnostics if item["severity"].lower() in {"warning", "error"}
    )
    diagnostic_status = (
        "failed" if any(item["severity"].lower() == "error" for item in diagnostics)
        else "review_required" if warning_count
        else "clear"
    )
    artifacts: dict[str, dict[str, str]] = {
        "calculated_profile_csv": {
            "path": str(profile_path.relative_to(output_dir)),
            "sha256": _sha256(profile_path),
        }
    }
    if refined_cif is not None:
        artifacts["refined_structure_cif"] = {
            "path": str(refined_cif.relative_to(output_dir)),
            "sha256": _sha256(refined_cif),
        }
    history_raw = raw_result.get("history_path")
    if history_raw is not None:
        history = Path(str(history_raw)).expanduser().resolve()
        if history.exists():
            if not history.is_file() or not history.is_relative_to(work_dir):
                raise ValueError("rietx history must remain under rietx_work")
            artifacts["rietx_history_jsonl"] = {
                "path": str(history.relative_to(output_dir)),
                "sha256": _sha256(history),
            }

    report = {
        "schema_version": "1.0.0",
        "operation": "xrd.refinement",
        "status": "completed",
        "engine": "rietx",
        "engine_status": str(raw_result.get("engine_status", "unknown")),
        "method": str(raw_result.get("method", request["method"])),
        "geometry": request["geometry"],
        "wavelength_angstrom": request["wavelength_angstrom"],
        "converged": str(raw_result.get("engine_status", "")).lower() == "converged",
        "statistics": {
            **statistics,
            "rwp_fraction": rwp_fraction,
            "rwp_percent": None if rwp_fraction is None else rwp_fraction * 100.0,
            "gof": gof,
        },
        "stages": list(raw_result.get("stages", []) or []),
        "phases": phase_rows,
        "diagnostics": diagnostics,
        "diagnostic_status": diagnostic_status,
        "qpa_status": (
            "available" if any(item["weight_percent"] is not None for item in phase_rows)
            else "not_available"
        ),
        "qpa_normalization_basis": "crystalline_phases_only",
        "scientific_qc": "not_assessed",
        "artifacts": artifacts,
        "warnings": [
            "Numerical convergence and cross-engine agreement do not establish scientific validity.",
            "QPA fractions, when available, are normalized over crystalline phases only.",
            "scientific_qc remains not_assessed pending human scientific review.",
        ],
    }
    report_path = output_dir / "refinement_report.json"
    with report_path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")

    return {
        "status": "completed",
        "engine": "rietx",
        "output_dir": str(output_dir),
        "work_dir": str(work_dir),
        "report_path": str(report_path),
        "profile_path": str(profile_path),
        "report": report,
    }


_SUBPROCESS_SCRIPT = r'''
import json
import sys
from pathlib import Path

payload = json.load(sys.stdin)
from data_analysis.xrd_backends.rietx_adapter import _run_rietx_api
raw = _run_rietx_api(payload, Path(payload["work_dir"]))
print(json.dumps(raw, ensure_ascii=False, allow_nan=False))
'''


def _run_direct_isolated(request: Mapping[str, Any], work_dir: Path) -> dict[str, Any]:
    """Keep current-interpreter rietx temporary files and working files isolated."""
    with _PROCESS_ISOLATION_LOCK:
        previous_cwd = Path.cwd()
        cache_env = {
            "TMPDIR": str(work_dir),
            "TEMP": str(work_dir),
            "TMP": str(work_dir),
            "PYTHONDONTWRITEBYTECODE": "1",
            "NUMBA_CACHE_DIR": str(work_dir / "numba_cache"),
            "MPLCONFIGDIR": str(work_dir / "mplconfig"),
            "XDG_CACHE_HOME": str(work_dir / "cache"),
        }
        env_keys = tuple(cache_env)
        previous_env = {key: os.environ.get(key) for key in env_keys}
        previous_tempdir = tempfile.tempdir
        previous_dont_write_bytecode = sys.dont_write_bytecode
        try:
            os.chdir(work_dir)
            os.environ.update(cache_env)
            tempfile.tempdir = str(work_dir)
            sys.dont_write_bytecode = True
            return _run_rietx_api(request, work_dir)
        finally:
            os.chdir(previous_cwd)
            tempfile.tempdir = previous_tempdir
            sys.dont_write_bytecode = previous_dont_write_bytecode
            for key, value in previous_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def run_rietx_refinement(
    request: Mapping[str, Any],
    output_dir: str | Path,
    *,
    rietx_python: str | Path | None = None,
    runner: Callable[[Mapping[str, Any], Path], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run rietx in Python 3.11+ or in an explicitly selected isolated runtime.

    The runtime probe is read-only. A blocked result is returned before
    output_dir or rietx_work is created. A runner is an offline-test injection
    point and deliberately bypasses the optional dependency probe.
    """
    target, work_dir = _check_empty_output(output_dir)
    normalized = _validate_request(request)
    normalized["work_dir"] = str(work_dir)

    raw_result: Mapping[str, Any]
    if runner is not None:
        available = True
        unavailable_reason = ""
    elif rietx_python is not None:
        try:
            executable = _resolve_executable(rietx_python)
        except OSError as exc:
            return blocked_result(str(exc))
        available, unavailable_reason = _probe_external_interpreter(executable)
        if not available:
            return blocked_result(unavailable_reason)
    else:
        available, unavailable_reason = _probe_current_interpreter()
        if not available:
            return blocked_result(unavailable_reason)

    if not available:
        return blocked_result(unavailable_reason)

    target.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=False)
    if runner is not None:
        raw_result = runner(normalized, work_dir)
    elif rietx_python is not None:
        source_root = str(Path(__file__).resolve().parents[2])
        old_pythonpath = os.environ.get("PYTHONPATH", "")
        pythonpath = os.pathsep.join(
            part for part in (source_root, old_pythonpath) if part
        )
        completed = subprocess.run(
            [executable, "-c", _SUBPROCESS_SCRIPT],
            input=json.dumps(normalized, ensure_ascii=False, allow_nan=False),
            capture_output=True,
            text=True,
            cwd=work_dir,
            check=False,
            env={
                **os.environ,
                "PYTHONPATH": pythonpath,
                "PYTHONDONTWRITEBYTECODE": "1",
                "TMPDIR": str(work_dir),
                "TEMP": str(work_dir),
                "TMP": str(work_dir),
                "NUMBA_CACHE_DIR": str(work_dir / "numba_cache"),
                "MPLCONFIGDIR": str(work_dir / "mplconfig"),
                "XDG_CACHE_HOME": str(work_dir / "cache"),
            },
        )
        if completed.returncode != 0:
            raise RuntimeError(
                "rietx subprocess failed: " + (completed.stderr.strip() or "unknown error")
            )
        try:
            raw_result = json.loads(completed.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError) as exc:
            raise RuntimeError("rietx subprocess did not return valid JSON") from exc
    else:
        try:
            raw_result = _run_direct_isolated(normalized, work_dir)
        except (ImportError, ModuleNotFoundError) as exc:
            # A dependency can disappear after its read-only subprocess probe.
            shutil.rmtree(work_dir, ignore_errors=True)
            if target.exists() and not any(target.iterdir()):
                target.rmdir()
            return blocked_result(f"rietx import failed after probe: {exc}")

    if not isinstance(raw_result, Mapping):
        raise TypeError("rietx runner must return a mapping")
    return _write_outputs(raw_result, normalized, target, work_dir)


__all__ = ["blocked_result", "run_rietx_refinement"]
