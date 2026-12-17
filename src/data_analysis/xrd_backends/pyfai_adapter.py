"""Optional pyFAI/FabIO adapter for area-detector XRD integration.

The core package remains dependency-free. pyFAI and FabIO are imported only
after the request, calibration and output location have passed read-only
validation. No geometry or wavelength is inferred.
"""
from __future__ import annotations

import csv
import hashlib
import importlib
import importlib.metadata
import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..xrd_models import InputArtifact, XRDPatternData
from .protocols import build_blocked_result

BLOCKED_EXTRA = "xrd-2d"
_RADIAL_UNITS = {
    "2th_deg": ("two_theta_deg", "degree"),
    "q_A^-1": ("q", "A^-1"),
    "q_nm^-1": ("q", "nm^-1"),
}
_REQUIRED_GEOMETRY = ("dist", "poni1", "poni2", "wavelength", "detector")


def _blocked(reason: str) -> dict[str, str]:
    return build_blocked_result("pyfai", "pyFAI+fabio", BLOCKED_EXTRA, reason)


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _positive_integer(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _existing_file(value: str | Path | None, name: str, *, suffix: str | None = None) -> Path | None:
    if value is None:
        return None
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ValueError(f"{name} must be a non-empty file path")
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"{name} must reference an existing regular file")
    if suffix is not None and path.suffix.lower() != suffix:
        raise ValueError(f"{name} must reference an existing {suffix} file")
    return path


def _validate_geometry(
    poni_file: str | Path | None,
    calibration: Mapping[str, Any] | None,
) -> tuple[Path | None, dict[str, Any] | None]:
    if poni_file is not None and calibration is not None:
        raise ValueError("provide either poni_file or calibration, not both")
    if poni_file is None and calibration is None:
        raise ValueError("an existing .poni file or complete explicit calibration is required")

    if poni_file is not None:
        return _existing_file(poni_file, "poni_file", suffix=".poni"), None

    if not isinstance(calibration, Mapping):
        raise TypeError("calibration must be a mapping with explicit pyFAI geometry")
    missing = [key for key in _REQUIRED_GEOMETRY if key not in calibration]
    if missing:
        raise ValueError(
            "explicit calibration is missing required geometry fields: " + ", ".join(missing)
        )

    normalized = dict(calibration)
    for key in ("dist", "poni1", "poni2", "wavelength"):
        normalized[key] = _finite_number(normalized[key], key)
    if normalized["dist"] <= 0:
        raise ValueError("dist must be positive")
    if normalized["wavelength"] <= 0:
        raise ValueError("wavelength must be positive and is expressed in metres")

    detector = normalized["detector"]
    if detector is None or isinstance(detector, bool) or (
        isinstance(detector, str) and not detector.strip()
    ) or isinstance(detector, (int, float)):
        raise ValueError("detector must explicitly identify a pyFAI detector")
    if isinstance(detector, Mapping):
        detector_name = detector.get("name")
        if not isinstance(detector_name, str) or not detector_name.strip():
            raise ValueError("detector mapping must provide a non-empty name")
        detector_config = detector.get("config", {})
        if not isinstance(detector_config, Mapping):
            raise ValueError("detector.config must be a mapping")
        normalized["detector"] = {
            "name": detector_name.strip(),
            "config": dict(detector_config),
        }
    elif isinstance(detector, str):
        normalized["detector"] = detector.strip()

    for key in ("rot1", "rot2", "rot3"):
        if key in normalized:
            normalized[key] = _finite_number(normalized[key], key)
    return None, normalized


def _validate_azimuth_range(value: Sequence[float] | None) -> tuple[float, float] | None:
    if value is None:
        return None
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 2:
        raise ValueError("azimuth_range must contain two finite degree bounds")
    lower, upper = (_finite_number(item, "azimuth_range bound") for item in value)
    if not (-180.0 <= lower < upper <= 180.0):
        raise ValueError("azimuth_range must satisfy -180 <= chi_min < chi_max <= 180 degrees")
    return lower, upper


def _validate_common(
    frame_paths: Sequence[str | Path] | str | Path,
    output_dir: str | Path,
    *,
    poni_file: str | Path | None,
    calibration: Mapping[str, Any] | None,
    npt: int,
    radial_unit: str,
    mask_file: str | Path | None,
    dark_file: str | Path | None,
    flat_file: str | Path | None,
    polarization_factor: float | None,
    azimuth_range: Sequence[float] | None,
) -> dict[str, Any]:
    if isinstance(frame_paths, (str, Path)):
        raw_frames: Sequence[str | Path] = [frame_paths]
    else:
        raw_frames = frame_paths
    if not isinstance(raw_frames, Sequence) or not raw_frames:
        raise ValueError("frame_paths must contain at least one detector frame")

    frames: list[Path] = []
    for index, raw_frame in enumerate(raw_frames):
        frame = _existing_file(raw_frame, f"frame_paths[{index}]")
        assert frame is not None
        frames.append(frame)
    if len({str(path) for path in frames}) != len(frames):
        raise ValueError("frame_paths must not contain the same resolved file more than once")

    target = Path(output_dir).expanduser().resolve()
    if target.exists():
        if not target.is_dir():
            raise NotADirectoryError(f"XRD output path is not a directory: {target}")
        if any(target.iterdir()):
            raise FileExistsError(f"refusing to overwrite non-empty output directory: {target}")

    poni, geometry = _validate_geometry(poni_file, calibration)
    point_count = _positive_integer(npt, "npt")
    if radial_unit not in _RADIAL_UNITS:
        raise ValueError("radial_unit must be one of: 2th_deg, q_A^-1, q_nm^-1")

    mask = _existing_file(mask_file, "mask_file")
    dark = _existing_file(dark_file, "dark_file")
    flat = _existing_file(flat_file, "flat_file")
    polarization = None
    if polarization_factor is not None:
        polarization = _finite_number(polarization_factor, "polarization_factor")
        if not -1.0 <= polarization <= 1.0:
            raise ValueError("polarization_factor must be between -1 and +1")

    return {
        "frames": frames,
        "output_dir": target,
        "poni_file": poni,
        "calibration": geometry,
        "npt": point_count,
        "radial_unit": radial_unit,
        "mask_file": mask,
        "dark_file": dark,
        "flat_file": flat,
        "polarization_factor": polarization,
        "azimuth_range": _validate_azimuth_range(azimuth_range),
    }


def _load_runtime() -> tuple[Any, Any] | dict[str, str]:
    """Import both optional packages lazily; a partial installation is BLOCKED."""
    try:
        pyfai = importlib.import_module("pyFAI")
    except (ImportError, OSError) as exc:
        return _blocked(f"pyFAI is unavailable: {exc}")
    try:
        fabio = importlib.import_module("fabio")
    except (ImportError, OSError) as exc:
        return _blocked(f"FabIO is unavailable: {exc}")
    return pyfai, fabio


def _make_integrator(pyfai: Any, request: Mapping[str, Any]) -> Any:
    poni_file = request["poni_file"]
    if poni_file is not None:
        loader = getattr(pyfai, "load", None)
        if not callable(loader):
            raise RuntimeError("installed pyFAI does not expose pyFAI.load")
        integrator = loader(str(poni_file))
    else:
        geometry = dict(request["calibration"])
        detector = geometry["detector"]
        if isinstance(detector, str):
            factory = getattr(pyfai, "detector_factory", None)
            if not callable(factory):
                raise RuntimeError("installed pyFAI does not expose detector_factory")
            geometry["detector"] = factory(detector)
        elif isinstance(detector, Mapping):
            factory = getattr(pyfai, "detector_factory", None)
            if not callable(factory):
                raise RuntimeError("installed pyFAI does not expose detector_factory")
            geometry["detector"] = factory(
                detector["name"], config=dict(detector.get("config", {}))
            )

        integrator_class = getattr(pyfai, "AzimuthalIntegrator", None)
        if integrator_class is None:
            for module_name in (
                "pyFAI.azimuthalIntegrator",
                "pyFAI.integrator.azimuthal",
            ):
                try:
                    module = importlib.import_module(module_name)
                except ImportError:
                    continue
                integrator_class = getattr(module, "AzimuthalIntegrator", None)
                if integrator_class is not None:
                    break
        if integrator_class is None:
            raise RuntimeError("installed pyFAI does not expose AzimuthalIntegrator")
        integrator = integrator_class(**geometry)

    _effective_geometry(integrator)
    return integrator


def _detector_label(detector: Any) -> str:
    if detector is None:
        return "unspecified"
    name = getattr(detector, "name", None)
    if isinstance(name, str) and name.strip():
        return name.strip()
    return type(detector).__name__


def _effective_geometry(integrator: Any) -> dict[str, Any]:
    values = {
        "dist": _finite_number(getattr(integrator, "dist", None), "effective dist"),
        "poni1": _finite_number(getattr(integrator, "poni1", None), "effective poni1"),
        "poni2": _finite_number(getattr(integrator, "poni2", None), "effective poni2"),
        "wavelength_m": _finite_number(
            getattr(integrator, "wavelength", None), "effective wavelength"
        ),
        "detector": _detector_label(getattr(integrator, "detector", None)),
    }
    if values["dist"] <= 0:
        raise ValueError("effective pyFAI distance must be positive")
    if values["wavelength_m"] <= 0:
        raise ValueError("effective pyFAI wavelength must be positive")
    values["wavelength_angstrom"] = values["wavelength_m"] * 1.0e10
    return values


def _version(module: Any, distribution: str) -> str | None:
    value = getattr(module, "__version__", None)
    if isinstance(value, str) and value.strip():
        return value.strip()
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None


def _open_image(fabio: Any, path: Path, opened: list[Any]) -> Any:
    image = fabio.open(str(path))
    opened.append(image)
    data = getattr(image, "data", None)
    if data is None:
        raise ValueError(f"FabIO returned no image data for {path}")
    shape = getattr(data, "shape", None)
    if shape is not None and len(shape) != 2:
        raise ValueError(f"detector input must be a 2D image: {path}")
    return data


def _extract_result(raw: Any) -> tuple[list[float], list[float], list[float] | None]:
    if isinstance(raw, Mapping):
        radial = raw.get("radial", raw.get("x"))
        intensity = raw.get("intensity", raw.get("y"))
        sigma = raw.get("sigma")
    elif all(hasattr(raw, name) for name in ("radial", "intensity")):
        radial = raw.radial
        intensity = raw.intensity
        sigma = getattr(raw, "sigma", None)
    elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)) and len(raw) >= 2:
        radial, intensity = raw[0], raw[1]
        sigma = raw[2] if len(raw) > 2 else None
    else:
        raise TypeError("pyFAI integration runner must return radial/intensity arrays and optional sigma")

    def values(source: Any, name: str) -> list[float]:
        if source is None:
            raise ValueError(f"pyFAI integration result is missing {name}")
        try:
            result = [_finite_number(item, f"{name}[]") for item in source]
        except TypeError as exc:
            raise ValueError(f"pyFAI integration result {name} must be a numeric sequence") from exc
        return result

    x_values = values(radial, "radial")
    y_values = values(intensity, "intensity")
    if len(x_values) < 3 or len(x_values) != len(y_values):
        raise ValueError("pyFAI radial and intensity arrays must have equal lengths of at least three")
    if any(right <= left for left, right in zip(x_values, x_values[1:])):
        raise ValueError("pyFAI radial coordinates must be strictly increasing")
    sigma_values = None if sigma is None else values(sigma, "sigma")
    if sigma_values is not None:
        if len(sigma_values) != len(x_values) or any(value < 0 for value in sigma_values):
            raise ValueError("pyFAI sigma must match the profile length and be non-negative")
    return x_values, y_values, sigma_values


def _safe_stem(frame: Path) -> str:
    label = re.sub(r"[^A-Za-z0-9._-]+", "_", frame.stem).strip("._-")
    return (label or "frame")[:64]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _input_hashes(request: Mapping[str, Any]) -> dict[str, str | None]:
    paths = {
        "poni_file": request["poni_file"],
        "mask_file": request["mask_file"],
        "dark_file": request["dark_file"],
        "flat_file": request["flat_file"],
    }
    return {
        key: _sha256(path) if path is not None else None
        for key, path in paths.items()
    }


def _write_profile(
    frame: Path,
    output_dir: Path,
    request: Mapping[str, Any],
    integrator: Any,
    fabio: Any,
    versions: Mapping[str, str | None],
    runner: Callable[[Any, Any, Mapping[str, Any]], Any] | None,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    opened: list[Any] = []
    try:
        image_data = _open_image(fabio, frame, opened)
        integration_kwargs: dict[str, Any] = {
            "unit": request["radial_unit"],
        }
        if request["mask_file"] is not None:
            integration_kwargs["mask"] = _open_image(fabio, request["mask_file"], opened)
        if request["dark_file"] is not None:
            integration_kwargs["dark"] = _open_image(fabio, request["dark_file"], opened)
        if request["flat_file"] is not None:
            integration_kwargs["flat"] = _open_image(fabio, request["flat_file"], opened)
        if request["polarization_factor"] is not None:
            integration_kwargs["polarization_factor"] = request["polarization_factor"]
        if request["azimuth_range"] is not None:
            integration_kwargs["azimuth_range"] = request["azimuth_range"]

        if runner is not None:
            raw_result = runner(image_data, integrator, {
                "npt": request["npt"],
                **integration_kwargs,
            })
        else:
            integrate = getattr(integrator, "integrate1d", None)
            if not callable(integrate):
                raise RuntimeError("pyFAI integrator does not expose integrate1d")
            raw_result = integrate(image_data, request["npt"], **integration_kwargs)
        radial, intensity, sigma = _extract_result(raw_result)
    finally:
        for image in reversed(opened):
            close = getattr(image, "close", None)
            if callable(close):
                close()

    stem = _safe_stem(frame)
    xy_path = output_dir / f"{stem}_1d.xy"
    csv_path = output_dir / "integration_1d.csv"
    report_path = output_dir / "integration_report.json"
    with xy_path.open("x", encoding="utf-8", newline="\n") as stream:
        for x_value, y_value in zip(radial, intensity):
            stream.write(f"{x_value:.17g} {y_value:.17g}\n")

    axis_name, axis_unit = _RADIAL_UNITS[request["radial_unit"]]
    axis_header = {
        "2th_deg": "two_theta_deg [degree]",
        "q_A^-1": "q [A^-1]",
        "q_nm^-1": "q [nm^-1]",
    }[request["radial_unit"]]
    with csv_path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow([axis_header, "intensity [counts]", "sigma [counts]"])
        for index, (x_value, y_value) in enumerate(zip(radial, intensity)):
            row: list[Any] = [x_value, y_value]
            row.append(sigma[index] if sigma is not None else "")
            writer.writerow(row)

    source_hash = _sha256(frame)
    effective = _effective_geometry(integrator)
    output_hashes = {
        xy_path.name: _sha256(xy_path),
        csv_path.name: _sha256(csv_path),
    }
    report = {
        "schema_version": "1.0.0",
        "status": "completed",
        "engine": "pyfai",
        "source_frame": str(frame),
        "source_frame_sha256": source_hash,
        "calibration_inputs": _input_hashes(request),
        "effective_geometry": effective,
        "pyfai_version": versions["pyFAI"],
        "fabio_version": versions["fabio"],
        "integration": {
            "npt": request["npt"],
            "radial_unit": request["radial_unit"],
            "polarization_factor": request["polarization_factor"],
            "azimuth_range_deg": (
                list(request["azimuth_range"]) if request["azimuth_range"] is not None else None
            ),
            "mask_applied": request["mask_file"] is not None,
            "dark_correction_applied": request["dark_file"] is not None,
            "flat_correction_applied": request["flat_file"] is not None,
            "sigma_available": sigma is not None,
            "point_count": len(radial),
        },
        "output_files_sha256": output_hashes,
        "report_sha256_note": (
            "The report does not hash itself; output_files_sha256 covers the XY and CSV products."
        ),
        "scientific_qc": "not_assessed",
        "real_sample": "not_provided",
        "acceptance_boundary": (
            "Acceptance requires validation against real 2D detector standard/reference sample data."
        ),
    }
    with report_path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")

    return {
        "status": "completed",
        "frame_path": str(frame),
        "output_dir": str(output_dir),
        "xy_path": str(xy_path),
        "integration_csv": str(csv_path),
        "integration_report": str(report_path),
        "source_frame_sha256": source_hash,
        "output_files_sha256": output_hashes,
        "scientific_qc": "not_assessed",
        "axis_name": axis_name,
        "axis_unit": axis_unit,
        "wavelength_angstrom": effective["wavelength_angstrom"],
    }


def _integrate(
    normalized: Mapping[str, Any],
    *,
    runner: Callable[[Any, Any, Mapping[str, Any]], Any] | None,
    series: bool,
) -> dict[str, Any]:
    runtime = _load_runtime()
    if isinstance(runtime, dict):
        return runtime
    pyfai, fabio = runtime
    integrator = _make_integrator(pyfai, normalized)
    versions = {
        "pyFAI": _version(pyfai, "pyFAI"),
        "fabio": _version(fabio, "fabio"),
    }
    root = normalized["output_dir"]
    root.mkdir(parents=True, exist_ok=True)

    if not series:
        return _write_profile(
            normalized["frames"][0], root, normalized, integrator, fabio, versions, runner
        )

    frame_results = []
    for frame in normalized["frames"]:
        identity = hashlib.sha256(str(frame).encode("utf-8")).hexdigest()[:12]
        frame_dir = root / f"{_safe_stem(frame)}_{identity}"
        frame_dir.mkdir(parents=False, exist_ok=False)
        frame_results.append(
            _write_profile(frame, frame_dir, normalized, integrator, fabio, versions, runner)
        )
    return {
        "status": "completed",
        "engine": "pyfai",
        "frame_count": len(frame_results),
        "output_dir": str(root),
        "frames": frame_results,
        "scientific_qc": "not_assessed",
        "real_sample": "not_provided",
    }


def integrate_2d_frame(
    frame_path: str | Path,
    output_dir: str | Path,
    *,
    poni_file: str | Path | None = None,
    calibration: Mapping[str, Any] | None = None,
    npt: int = 2000,
    radial_unit: str = "2th_deg",
    mask_file: str | Path | None = None,
    dark_file: str | Path | None = None,
    flat_file: str | Path | None = None,
    polarization_factor: float | None = None,
    azimuth_range: Sequence[float] | None = None,
    runner: Callable[[Any, Any, Mapping[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Integrate one detector frame to a traceable 1-D XY/CSV profile.

    The optional runner signature is runner(image_data, integrator, kwargs).
    It replaces only the pyFAI integration call, allowing deterministic offline
    tests while retaining real input loading, calibration checks and output logic.
    """
    normalized = _validate_common(
        frame_path,
        output_dir,
        poni_file=poni_file,
        calibration=calibration,
        npt=npt,
        radial_unit=radial_unit,
        mask_file=mask_file,
        dark_file=dark_file,
        flat_file=flat_file,
        polarization_factor=polarization_factor,
        azimuth_range=azimuth_range,
    )
    if runner is not None and not callable(runner):
        raise TypeError("runner must be callable")
    return _integrate(normalized, runner=runner, series=False)


def integrate_2d_series(
    frame_paths: Sequence[str | Path],
    output_dir: str | Path,
    *,
    poni_file: str | Path | None = None,
    calibration: Mapping[str, Any] | None = None,
    npt: int = 2000,
    radial_unit: str = "2th_deg",
    mask_file: str | Path | None = None,
    dark_file: str | Path | None = None,
    flat_file: str | Path | None = None,
    polarization_factor: float | None = None,
    azimuth_range: Sequence[float] | None = None,
    runner: Callable[[Any, Any, Mapping[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Integrate multiple detector frames into separate, collision-resistant folders."""
    normalized = _validate_common(
        frame_paths,
        output_dir,
        poni_file=poni_file,
        calibration=calibration,
        npt=npt,
        radial_unit=radial_unit,
        mask_file=mask_file,
        dark_file=dark_file,
        flat_file=flat_file,
        polarization_factor=polarization_factor,
        azimuth_range=azimuth_range,
    )
    if runner is not None and not callable(runner):
        raise TypeError("runner must be callable")
    return _integrate(normalized, runner=runner, series=True)


class PyFAIBackend:
    """Runtime-checkable Diffraction2DReductionBackend implementation."""

    @property
    def engine_name(self) -> str:
        return "pyfai"

    def reduce_frames(
        self,
        frame_paths: Sequence[str | Path],
        calibration: Mapping[str, Any],
        *,
        parameters: Mapping[str, Any] | None = None,
    ) -> XRDPatternData | dict[str, str]:
        """Reduce frames and adapt the result into the repository XRD pattern model.

        parameters must contain output_dir. For multiple frames, aggregation
        must explicitly be either sum or mean; no implicit replicate averaging
        is performed.
        """
        if not isinstance(calibration, Mapping):
            raise TypeError("calibration must be a mapping")
        options = dict(parameters or {})
        output_dir = options.pop("output_dir", None)
        if output_dir is None:
            raise ValueError("parameters.output_dir is required for persisted 2D reduction")
        aggregation = options.pop("aggregation", None)
        if isinstance(frame_paths, (str, Path)):
            frames: Sequence[str | Path] = [frame_paths]
        else:
            frames = frame_paths
        if len(frames) > 1 and aggregation not in {"sum", "mean"}:
            raise ValueError("multiple frames require explicit aggregation='sum' or 'mean'")

        calibration_options = dict(calibration)
        poni_file = calibration_options.pop("poni_file", None)
        if poni_file is not None:
            if calibration_options:
                raise ValueError("calibration with poni_file must not include geometry overrides")
            geometry = None
        else:
            geometry = calibration_options

        result = integrate_2d_series(
            frames,
            output_dir,
            poni_file=poni_file,
            calibration=geometry,
            **options,
        )
        if result.get("status") == "BLOCKED":
            return result

        frame_results = result["frames"]
        profiles: list[tuple[list[float], list[float]]] = []
        for item in frame_results:
            with Path(item["integration_csv"]).open("r", encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            header = rows[0].keys() if rows else ()
            axis_column = next((key for key in header if key.startswith(("two_theta_deg", "q "))), None)
            if axis_column is None:
                raise ValueError("integrated CSV does not contain a supported radial axis")
            try:
                x_values = [
                    _finite_number(float(row[axis_column]), "integrated radial coordinate")
                    for row in rows
                ]
                y_values = [
                    _finite_number(float(row["intensity [counts]"]), "integrated intensity")
                    for row in rows
                ]
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "integrated CSV radial coordinates and intensities must be finite numbers"
                ) from exc
            profiles.append((x_values, y_values))

        reference_x = profiles[0][0]
        if any(
            len(x_values) != len(reference_x)
            or any(not math.isclose(left, right, rel_tol=1e-10, abs_tol=1e-12)
                   for left, right in zip(reference_x, x_values))
            for x_values, _ in profiles[1:]
        ):
            raise ValueError("multi-frame radial axes do not match; aggregation is unsafe")
        combined = [
            sum(profile[1][index] for profile in profiles)
            for index in range(len(reference_x))
        ]
        if aggregation == "mean" and len(profiles) > 1:
            combined = [value / len(profiles) for value in combined]

        radial_unit = str((parameters or {}).get("radial_unit", "2th_deg"))
        axis_name, axis_unit = _RADIAL_UNITS[radial_unit]
        artifacts = tuple(
            InputArtifact(str(Path(frame).expanduser().resolve()), _sha256(Path(frame).expanduser().resolve()))
            for frame in frames
        )
        report_path = Path(frame_results[0]["integration_report"])
        report = json.loads(report_path.read_text(encoding="utf-8"))
        return XRDPatternData(
            pattern_id=_safe_stem(Path(frames[0]).expanduser()),
            x_values=tuple(reference_x),
            y_values=tuple(combined),
            axis_name=axis_name,
            signal_name="intensity",
            axis_unit=axis_unit,
            signal_unit="counts",
            wavelength_angstrom=report["effective_geometry"]["wavelength_angstrom"],
            input_artifacts=artifacts,
            metadata=(
                ("engine", "pyfai"),
                ("aggregation", aggregation or "single_frame"),
                ("scientific_qc", "not_assessed"),
                ("output_dir", str(Path(output_dir).expanduser().resolve())),
            ),
        )


__all__ = ["PyFAIBackend", "integrate_2d_frame", "integrate_2d_series"]
