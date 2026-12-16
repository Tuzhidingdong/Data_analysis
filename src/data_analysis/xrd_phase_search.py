"""DARA/BGMN multi-phase XRD search and deterministic evidence review.

All engine work is isolated under output_dir/dara_work. Results are hypotheses
only; this module never confirms a scientific phase assignment or uses an LLM.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import shutil
from pathlib import Path
from typing import Any, Mapping, Sequence

from data_analysis.xrd_backends.dara_adapter import execute_dara_search, probe_dara

SCHEMA_VERSION = "1.0.0"
OPERATION_VERSION = "1.0.0"
_STRONG_PEAK_RELATIVE_INTENSITY_PCT = 10.0
_ABNORMAL_FWHM_DEG = 1.0
_ABNORMAL_LATTICE_STRAIN_FRACTION = 0.01


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _finite(value: Any, label: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    return number


def _finite_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _value(obj: Any, key: str, default: Any = None) -> Any:
    return obj.get(key, default) if isinstance(obj, Mapping) else getattr(obj, key, default)


def _validate_configuration(
    wavelength_angstrom: float | None,
    geometry: str | None,
    max_phases: int,
) -> tuple[float, str]:
    if wavelength_angstrom is None:
        raise ValueError("wavelength_angstrom is required and must be positive")
    wavelength = _finite(wavelength_angstrom, "wavelength_angstrom")
    if wavelength <= 0:
        raise ValueError("wavelength_angstrom must be positive")
    if not isinstance(geometry, str) or not geometry.strip():
        raise ValueError("geometry is required and must be a non-empty string")
    if type(max_phases) is not int or max_phases < 1:
        raise ValueError("max_phases must be a positive integer")
    return wavelength, geometry.strip()


def _write_xy(path: Path, x_values: Sequence[float], y_values: Sequence[float]) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        for angle, intensity in zip(x_values, y_values):
            stream.write(f"{angle:.12g} {intensity:.12g}\n")


def _input_pattern(
    pattern_path_or_dict: str | Path | Mapping[str, Any], work_dir: Path
) -> tuple[Path, dict[str, Any], list[str]]:
    warnings: list[str] = []
    if isinstance(pattern_path_or_dict, Mapping):
        if "x_values" in pattern_path_or_dict and "y_values" in pattern_path_or_dict:
            x_values = pattern_path_or_dict["x_values"]
            y_values = pattern_path_or_dict["y_values"]
        elif isinstance(pattern_path_or_dict.get("scans"), list):
            scans = pattern_path_or_dict["scans"]
            if len(scans) != 1:
                raise ValueError("DARA phase search accepts one explicit scan per run")
            x_values = scans[0].get("axis_values")
            y_values = scans[0].get("signal_values")
        else:
            raise ValueError(
                "pattern dictionary must contain x_values/y_values or one scans[] entry"
            )
        if not isinstance(x_values, Sequence) or isinstance(x_values, (str, bytes)):
            raise ValueError("pattern x_values must be a numeric sequence")
        if not isinstance(y_values, Sequence) or isinstance(y_values, (str, bytes)):
            raise ValueError("pattern y_values must be a numeric sequence")
        x = [_finite(item, "pattern x value") for item in x_values]
        y = [_finite(item, "pattern y value") for item in y_values]
        if len(x) < 3 or len(x) != len(y):
            raise ValueError("pattern x/y arrays must have equal lengths of at least three")
        if any(right <= left for left, right in zip(x, x[1:])):
            raise ValueError("pattern x_values must be strictly increasing")
        canonical = json.dumps(
            {"x_values": x, "y_values": y},
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        target = work_dir / "input_pattern.xy"
        _write_xy(target, x, y)
        return target, {
            "kind": "mapping",
            "path": None,
            "sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            "format": "xy",
            "point_count": len(x),
            "x_values": x,
            "y_values": y,
        }, warnings

    source = Path(pattern_path_or_dict).expanduser().resolve(strict=True)
    if not source.is_file():
        raise ValueError("pattern_path_or_dict must point to a file")
    source_hash = _sha256(source)
    suffix = source.suffix.casefold()
    if suffix in {".xy", ".xye", ".txt", ".scn", ".xrdml"}:
        from data_analysis.xrd import parse_xy, parse_xrdml

        if suffix == ".xrdml":
            parsed = parse_xrdml(source)
            scans = parsed["scans"]
            scan = scans[0]
            axis_name = str(scan.get("axis_name", "")).casefold()
            if not any(item in axis_name for item in ("2theta", "2 theta", "2θ")):
                raise ValueError("DARA phase search requires an XRDML 2theta position axis")
            if len(scans) > 1:
                warnings.append(
                    "The input contains multiple XRDML scans; only the first scan was "
                    "selected for this single-pattern DARA search."
                )
            x = [_finite(item, "pattern x value") for item in scan["axis_values"]]
            y = [_finite(item, "pattern y value") for item in scan["signal_values"]]
        else:
            parsed = parse_xy(source)
            x = parsed["x_values"]
            y = parsed["y_values"]
            if parsed.get("malformed_rows"):
                warnings.append(
                    f"{len(parsed['malformed_rows'])} malformed XY row(s) were excluded."
                )
        if len(x) < 3 or len(x) != len(y):
            raise ValueError("the selected XRD scan must contain at least three x/y points")
        if any(right <= left for left, right in zip(x, x[1:])):
            raise ValueError("XRD pattern x-axis must be strictly increasing")
        target = work_dir / "input_pattern.xy"
        _write_xy(target, x, y)
        return target, {
            "kind": "file",
            "path": str(source),
            "sha256": source_hash,
            "format": suffix.lstrip("."),
            "point_count": len(x),
            "x_values": x,
            "y_values": y,
        }, warnings

    if suffix not in {".raw", ".rasx"}:
        raise ValueError(
            "supported XRD file inputs are .xy, .xye, .txt, .scn, .xrdml, .raw and .rasx"
        )
    target = work_dir / f"input_pattern{suffix}"
    shutil.copy2(source, target)
    return target, {
        "kind": "file",
        "path": str(source),
        "sha256": source_hash,
        "format": suffix.lstrip("."),
        "point_count": None,
        "x_values": None,
        "y_values": None,
    }, warnings


def _resolve_cifs(cif_database_dir: str | Path | Sequence[str | Path]) -> list[Path]:
    if isinstance(cif_database_dir, (str, Path)):
        database = Path(cif_database_dir).expanduser().resolve(strict=True)
        if not database.is_dir():
            raise ValueError("cif_database_dir must be an existing directory")
        paths = sorted(
            (
                item.resolve() for item in database.rglob("*")
                if item.is_file() and item.suffix.casefold() == ".cif"
            ),
            key=lambda item: item.as_posix().casefold(),
        )
    else:
        if isinstance(cif_database_dir, (bytes,)) or not isinstance(cif_database_dir, Sequence):
            raise ValueError("cif_database_dir must be a directory or explicit CIF path sequence")
        paths = sorted(
            (Path(item).expanduser().resolve(strict=True) for item in cif_database_dir),
            key=lambda item: item.as_posix().casefold(),
        )
        if any(not item.is_file() or item.suffix.casefold() != ".cif" for item in paths):
            raise ValueError("explicit CIF candidates must all be existing .cif files")
    if not paths:
        raise ValueError("the explicit CIF database contains no .cif candidates")
    if len(set(paths)) != len(paths):
        raise ValueError("duplicate CIF candidate paths are not allowed")
    return paths


def _filter_cifs(
    paths: Sequence[Path], allowed_elements: Sequence[str] | None
) -> tuple[list[Path], list[str]]:
    if allowed_elements is None:
        return list(paths), []
    if isinstance(allowed_elements, (str, bytes)) or not allowed_elements:
        raise ValueError("allowed_elements must be a non-empty sequence of element symbols")
    allowed: set[str] = set()
    for element in allowed_elements:
        if not isinstance(element, str) or not element.strip():
            raise ValueError("allowed_elements must contain non-empty element symbols")
        token = element.strip()
        if len(token) > 2 or not token[0].isupper() or (
            len(token) == 2 and not token[1].islower()
        ):
            raise ValueError(f"invalid element symbol in allowed_elements: {element!r}")
        allowed.add(token)
    try:
        from pymatgen.core import Structure
    except ImportError as exc:
        raise RuntimeError(
            "allowed_elements filtering requires pymatgen from the optional materials extra"
        ) from exc

    selected: list[Path] = []
    for path in paths:
        try:
            structure = Structure.from_file(str(path))
            elements = {element.symbol for element in structure.composition.elements}
        except Exception as exc:
            raise ValueError(f"cannot read CIF composition for {path}: {exc}") from exc
        if elements and elements.issubset(allowed):
            selected.append(path)
    excluded = len(paths) - len(selected)
    warnings = [f"{excluded} CIF candidate(s) were excluded by allowed_elements."] if excluded else []
    if not selected:
        raise ValueError("no CIF candidates remain after allowed_elements filtering")
    return selected, warnings


def _copy_cifs(
    paths: Sequence[Path], destination: Path
) -> tuple[list[Path], dict[str, dict[str, str]]]:
    destination.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    provenance: dict[str, dict[str, str]] = {}
    used_names: set[str] = set()
    for source in paths:
        digest = _sha256(source)
        name = source.name
        if name.casefold() in used_names:
            name = f"{digest[:10]}_{source.name}"
        used_names.add(name.casefold())
        target = destination / name
        shutil.copy2(source, target)
        copied.append(target)
        provenance[str(target.resolve())] = {
            "source_path": str(source),
            "work_path": str(target.resolve()),
            "sha256": digest,
        }
    return copied, provenance


def _detect_peaks(
    x_values: Sequence[float] | None, y_values: Sequence[float] | None
) -> list[dict[str, float | None]]:
    if x_values is None or y_values is None or len(x_values) < 3:
        return []
    maximum = max(y_values)
    if maximum <= 0:
        return []
    peaks: list[dict[str, float | None]] = []
    for index in range(1, len(y_values) - 1):
        height = y_values[index]
        if height < maximum * 0.01:
            continue
        if not (height >= y_values[index - 1] and height > y_values[index + 1]):
            continue
        baseline = max(0.0, min(y_values[index - 1], y_values[index + 1]))
        half_height = baseline + (height - baseline) / 2.0
        left = None
        for cursor in range(index - 1, -1, -1):
            if y_values[cursor] <= half_height <= y_values[cursor + 1]:
                delta = y_values[cursor + 1] - y_values[cursor]
                fraction = (half_height - y_values[cursor]) / delta if delta else 0.0
                left = x_values[cursor] + fraction * (x_values[cursor + 1] - x_values[cursor])
                break
        right = None
        for cursor in range(index, len(y_values) - 1):
            if y_values[cursor] >= half_height >= y_values[cursor + 1]:
                delta = y_values[cursor + 1] - y_values[cursor]
                fraction = (half_height - y_values[cursor]) / delta if delta else 0.0
                right = x_values[cursor] + fraction * (x_values[cursor + 1] - x_values[cursor])
                break
        width = right - left if left is not None and right is not None else None
        peaks.append({
            "two_theta_deg": float(x_values[index]),
            "intensity": float(height),
            "fwhm_deg": float(width) if width is not None else None,
        })
    return peaks


def _peak_rows(value: Any) -> list[tuple[float, float]]:
    if value is None:
        return []
    if hasattr(value, "tolist"):
        value = value.tolist()
    try:
        iterable = list(value)
    except TypeError:
        return []
    rows = []
    for row in iterable:
        if hasattr(row, "tolist"):
            row = row.tolist()
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        angle = _finite_or_none(row[0])
        intensity = _finite_or_none(row[1])
        if angle is not None and intensity is not None:
            rows.append((angle, intensity))
    return rows


def _flatten_finite(value: Any) -> list[float]:
    if value is None:
        return []
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = _finite_or_none(value)
        return [number] if number is not None else []
    if isinstance(value, (list, tuple)):
        return [number for item in value for number in _flatten_finite(item)]
    return []


def _phase_groups(
    raw_groups: Any, cif_provenance: Mapping[str, dict[str, str]], work_dir: Path
) -> list[dict[str, Any]]:
    groups = []
    for group_index, raw_group in enumerate(raw_groups or [], start=1):
        if isinstance(raw_group, (str, Path)) or _value(raw_group, "path") is not None:
            raw_group = [raw_group]
        alternatives = []
        for raw_phase in raw_group:
            raw_path = _value(raw_phase, "path", raw_phase)
            path = Path(raw_path).expanduser()
            if not path.is_absolute():
                path = work_dir / path
            resolved = str(path.resolve())
            provenance = cif_provenance.get(resolved, {})
            alternatives.append({
                "cif_path": provenance.get("source_path", resolved),
                "work_path": provenance.get("work_path", resolved),
                "cif_sha256": provenance.get("sha256"),
            })
        if alternatives:
            groups.append({"phase_group": group_index, "alternatives": alternatives})
    return groups


def _rwp(result: Any) -> float | None:
    candidate = _value(result, "rwp_pct")
    if candidate is None:
        candidate = _value(result, "rwp")
    if candidate is None:
        refinement = _value(result, "refinement_result")
        candidate = _value(_value(refinement, "lst_data"), "rwp")
    return _finite_or_none(candidate)


def _missing_peaks(result: Any) -> list[tuple[float, float]]:
    value = _value(result, "missing_peaks")
    if value is None:
        refinement = _value(result, "refinement_result")
        value = _value(_value(refinement, "refinement_metrics"), "missing_peaks")
    if value is None:
        value = _value(result, "unmatched_peaks")
    return _peak_rows(value)


def _candidate_record(
    result: Any,
    rank: int,
    cif_provenance: Mapping[str, dict[str, str]],
    work_dir: Path,
    observed_peaks: Sequence[dict[str, float | None]],
    maximum_intensity: float | None,
) -> dict[str, Any]:
    phase_groups = _phase_groups(_value(result, "phases", []), cif_provenance, work_dir)
    rwp = _rwp(result)
    unmatched = []
    for angle, intensity in _missing_peaks(result):
        relative = (
            intensity / maximum_intensity * 100.0
            if maximum_intensity is not None and maximum_intensity > 0
            else None
        )
        unmatched.append({
            "two_theta_deg": angle,
            "intensity": intensity,
            "relative_intensity_pct": relative,
            "is_high_intensity": (
                relative is not None and relative >= _STRONG_PEAK_RELATIVE_INTENSITY_PCT
            ),
        })

    explicit_matched = _value(result, "matched_peak_count")
    if explicit_matched is not None:
        numeric_count = _finite(explicit_matched, "matched_peak_count")
        if numeric_count < 0 or not numeric_count.is_integer():
            raise ValueError("DARA returned an invalid matched_peak_count")
        matched_count: int | None = int(numeric_count)
        matched_count_is_estimate = False
    elif observed_peaks:
        matched_count = max(0, len(observed_peaks) - len(unmatched))
        matched_count_is_estimate = True
    else:
        matched_count = None
        matched_count_is_estimate = False

    strains = _flatten_finite(_value(result, "lattice_strains"))
    foms = _flatten_finite(_value(result, "foms"))
    abnormal_widths = [
        peak for peak in observed_peaks
        if peak["fwhm_deg"] is not None and peak["fwhm_deg"] > _ABNORMAL_FWHM_DEG
    ]
    abnormal_strains = [
        value for value in strains if abs(value) > _ABNORMAL_LATTICE_STRAIN_FRACTION
    ]
    strong_unmatched = [item for item in unmatched if item["is_high_intensity"]]

    return {
        "candidate_id": f"candidate_{rank:03d}",
        "rank": rank,
        "status": "candidate",
        "phase_count": len(phase_groups),
        "phase_groups": phase_groups,
        "supporting_evidence": {
            "matched_peak_count": matched_count,
            "matched_peak_count_is_estimate": matched_count_is_estimate,
            "detected_observed_peak_count": len(observed_peaks) if observed_peaks else None,
            "rwp_pct": rwp,
            "figure_of_merit_values": foms,
            "lattice_strain_values_fraction": strains,
        },
        "risk_evidence": {
            "unmatched_experimental_peak_count": len(unmatched),
            "unmatched_experimental_peaks": unmatched,
            "high_intensity_unmatched_peak_count": len(strong_unmatched),
            "high_intensity_unmatched_peak_positions_2theta_deg": [
                item["two_theta_deg"] for item in strong_unmatched
            ],
            "abnormal_peak_width_threshold_fwhm_deg": _ABNORMAL_FWHM_DEG,
            "abnormal_peak_width_count": len(abnormal_widths),
            "abnormal_peak_widths": abnormal_widths,
            "abnormal_lattice_strain_threshold_fraction": _ABNORMAL_LATTICE_STRAIN_FRACTION,
            "abnormal_lattice_strain_count": len(abnormal_strains),
            "abnormal_lattice_strains_fraction": abnormal_strains,
            "lattice_strains_fraction": strains,
            "other_calculated_extra_peaks": [
                {"two_theta_deg": angle, "intensity": intensity}
                for angle, intensity in _peak_rows(_value(result, "extra_peaks"))
            ],
        },
    }


def _write_csv(
    path: Path, fieldnames: Sequence[str], rows: Sequence[Mapping[str, Any]]
) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _ensure_output_available(target: Path) -> None:
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise FileExistsError(
            f"refusing to overwrite or mix XRD phase-search outputs in non-empty directory: {target}"
        )
    if (target / "dara_work").exists():
        raise FileExistsError(f"refusing to reuse existing DARA work directory: {target / 'dara_work'}")


def _check_output_location(
    target: Path,
    input_path: Path | None,
    cif_source: str | Path | Sequence[str | Path],
    cif_paths: Sequence[Path],
) -> None:
    if input_path is not None and (target == input_path or target == input_path.parent or input_path.parent in target.parents):
        raise ValueError("output_dir must be separate from the source pattern and its parent")
    if any(part.casefold() in {"raw", "original_received"} for part in target.parts):
        raise ValueError("derived XRD outputs must not be written inside raw/original_received")
    if isinstance(cif_source, (str, Path)):
        database = Path(cif_source).expanduser().resolve()
        if target == database or database in target.parents:
            raise ValueError("output_dir must not be inside the read-only CIF database directory")
    for path in cif_paths:
        if target == path.parent or path.parent in target.parents:
            raise ValueError("output_dir must not be inside a read-only CIF input directory")


def run_phase_search(
    pattern_path_or_dict: str | Path | Mapping[str, Any],
    output_dir: str | Path,
    *,
    cif_database_dir: str | Path | Sequence[str | Path],
    wavelength_angstrom: float | None = None,
    geometry: str | None = None,
    allowed_elements: Sequence[str] | None = None,
    max_phases: int = 4,
    instrument_profile_path: str | Path | None = None,
    bgmn_executable: str | Path | None = None,
    backend: Any = None,
) -> dict[str, Any]:
    """Run DARA/BGMN and persist ranked but unconfirmed phase hypotheses.

    Without instrument_profile_path, geometry is treated as a DARA installed
    instrument-profile selector. If a GEQ path is supplied, it drives the
    instrument model while geometry remains in the recorded acquisition metadata.
    """
    wavelength, geometry_name = _validate_configuration(
        wavelength_angstrom, geometry, max_phases
    )
    input_path = (
        Path(pattern_path_or_dict).expanduser().resolve()
        if isinstance(pattern_path_or_dict, (str, Path))
        else None
    )
    cif_paths = _resolve_cifs(cif_database_dir)
    filtered_cifs, filter_warnings = _filter_cifs(cif_paths, allowed_elements)
    target = Path(output_dir).expanduser().resolve()
    _check_output_location(target, input_path, cif_database_dir, filtered_cifs)

    profile_source = None
    if instrument_profile_path is not None:
        profile_source = Path(instrument_profile_path).expanduser().resolve(strict=True)
        if not profile_source.is_file() or profile_source.suffix.casefold() != ".geq":
            raise ValueError("instrument_profile_path must be an existing .geq file")

    # Reject existing products before any engine probing or invocation. This
    # check is read-only and therefore preserves side-effect-free BLOCKED returns.
    _ensure_output_available(target)
    probe = probe_dara(bgmn_executable)
    if probe["status"] == "BLOCKED":
        return probe

    if profile_source is None and getattr(probe["module"], "__file__", None):
        devices_dir = (
            Path(probe["module"].__file__).resolve().parent
            / "data"
            / "BGMN-Templates"
            / "Devices"
        )
        profile_name = Path(geometry_name).name.removesuffix(".geq")
        if not (devices_dir / f"{profile_name}.geq").is_file():
            raise ValueError(
                "geometry must identify an installed DARA instrument-profile name "
                "when instrument_profile_path is omitted; pass a calibrated .geq "
                "instrument_profile_path for other geometries."
            )

    target.mkdir(parents=True, exist_ok=True)
    work_dir = target / "dara_work"
    work_dir.mkdir()
    copied_cifs, cif_provenance = _copy_cifs(filtered_cifs, work_dir / "cifs")
    pattern_for_engine, input_metadata, input_warnings = _input_pattern(
        pattern_path_or_dict, work_dir
    )
    profile_for_engine = None
    if profile_source is not None:
        profile_for_engine = work_dir / "instrument_profile.geq"
        shutil.copy2(profile_source, profile_for_engine)

    observed_peaks = _detect_peaks(input_metadata["x_values"], input_metadata["y_values"])
    maximum_intensity = (
        max(input_metadata["y_values"])
        if input_metadata["y_values"] is not None else None
    )
    cif_hashes_before = {str(path): _sha256(path) for path in filtered_cifs}
    pattern_hash_before = (
        _sha256(input_path) if input_path is not None and input_path.is_file() else None
    )

    search_results = execute_dara_search(
        probe,
        pattern_path=pattern_for_engine,
        cif_paths=copied_cifs,
        wavelength_angstrom=wavelength,
        geometry=geometry_name,
        work_dir=work_dir,
        max_phases=max_phases,
        instrument_profile_path=profile_for_engine,
        backend=backend,
    )
    if pattern_hash_before is not None and _sha256(input_path) != pattern_hash_before:
        raise RuntimeError("DARA modified the original XRD pattern; input immutability check failed")
    changed_cifs = [
        path for path, digest in cif_hashes_before.items()
        if _sha256(Path(path)) != digest
    ]
    if changed_cifs:
        raise RuntimeError("DARA modified read-only CIF inputs: " + ", ".join(changed_cifs))
    if not search_results:
        raise RuntimeError("DARA returned no phase-search hypotheses")

    ordered = sorted(
        enumerate(search_results),
        key=lambda pair: (
            _rwp(pair[1]) is None,
            _rwp(pair[1]) if _rwp(pair[1]) is not None else math.inf,
            pair[0],
        ),
    )
    candidates = [
        _candidate_record(
            item, rank, cif_provenance, work_dir, observed_peaks, maximum_intensity
        )
        for rank, (_, item) in enumerate(ordered, start=1)
    ]
    # max_phases limits phases per assemblage, not the number of hypotheses.
    # Preserve every result returned by DARA rather than collapsing to one answer.
    best = candidates[0]
    best_unmatched = best["risk_evidence"]["unmatched_experimental_peaks"]

    phase_rows = []
    for candidate in candidates:
        groups = candidate["phase_groups"] or [{"phase_group": None, "alternatives": []}]
        for group in groups:
            alternatives = group["alternatives"] or [None]
            for alternative in alternatives:
                phase_rows.append({
                    "candidate_id": candidate["candidate_id"],
                    "rank": candidate["rank"],
                    "status": candidate["status"],
                    "rwp_pct": candidate["supporting_evidence"]["rwp_pct"],
                    "phase_count": candidate["phase_count"],
                    "phase_group": group["phase_group"],
                    "cif_path": alternative["cif_path"] if alternative else "",
                    "cif_sha256": alternative["cif_sha256"] if alternative else "",
                    "matched_peak_count": candidate["supporting_evidence"]["matched_peak_count"],
                    "unmatched_peak_count": candidate["risk_evidence"]["unmatched_experimental_peak_count"],
                    "high_intensity_unmatched_peak_count": candidate["risk_evidence"]["high_intensity_unmatched_peak_count"],
                    "abnormal_peak_width_count": candidate["risk_evidence"]["abnormal_peak_width_count"],
                    "abnormal_lattice_strain_count": candidate["risk_evidence"]["abnormal_lattice_strain_count"],
                })

    unmatched_rows = []
    for peak in best_unmatched:
        angle = peak["two_theta_deg"]
        sine = math.sin(math.radians(angle / 2.0))
        d_spacing = wavelength / (2.0 * sine) if sine > 0 else None
        unmatched_rows.append({
            "candidate_id": best["candidate_id"],
            "two_theta_deg": angle,
            "d_spacing_angstrom": d_spacing,
            "intensity": peak["intensity"],
            "relative_intensity_pct": peak["relative_intensity_pct"],
            "is_high_intensity": peak["is_high_intensity"],
        })

    phase_csv = target / "candidate_phases.csv"
    unmatched_csv = target / "unmatched_peaks.csv"
    _write_csv(
        phase_csv,
        [
            "candidate_id", "rank", "status", "rwp_pct", "phase_count", "phase_group",
            "cif_path", "cif_sha256", "matched_peak_count", "unmatched_peak_count",
            "high_intensity_unmatched_peak_count", "abnormal_peak_width_count",
            "abnormal_lattice_strain_count",
        ],
        phase_rows,
    )
    _write_csv(
        unmatched_csv,
        [
            "candidate_id", "two_theta_deg", "d_spacing_angstrom", "intensity",
            "relative_intensity_pct", "is_high_intensity",
        ],
        unmatched_rows,
    )

    warnings = [
        "All phase assemblages are candidate hypotheses; no phase is confirmed by this operation.",
        "DARA Rietveld fit and peak markers are screening evidence, not independent scientific validation.",
        "Peak-width abnormality uses a fixed 1.0 degree FWHM screening threshold and is instrument-dependent.",
        "Lattice strain above 1% is flagged for review; it is not by itself proof of a wrong phase.",
    ]
    warnings.extend(filter_warnings)
    warnings.extend(input_warnings)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "operation_id": "xrd.phase.search",
        "operation_version": OPERATION_VERSION,
        "status": "completed",
        "engine": "dara",
        "software_version": probe.get("software_version"),
        "input": {
            "kind": input_metadata["kind"],
            "path": input_metadata["path"],
            "sha256": input_metadata["sha256"],
            "format": input_metadata["format"],
            "point_count": input_metadata["point_count"],
        },
        "cif_database": {
            "explicit_source_count": len(cif_paths),
            "candidate_count": len(filtered_cifs),
            "files": [
                {"path": str(path), "sha256": cif_hashes_before[str(path)]}
                for path in filtered_cifs
            ],
        },
        "parameters": {
            "wavelength_angstrom": wavelength,
            "dara_wavelength_nm": wavelength / 10.0,
            "geometry": geometry_name,
            "instrument_profile_path": str(profile_source) if profile_source else None,
            "instrument_profile_sha256": _sha256(profile_source) if profile_source else None,
            "allowed_elements": list(allowed_elements) if allowed_elements is not None else None,
            "max_phases": max_phases,
            "bgmn_executable": str(probe["bgmn_executable"]),
            "bgmn_executable_sha256": _sha256(probe["bgmn_executable"]),
        },
        "candidate_count": len(candidates),
        "candidates": candidates,
        "best_candidate_id": best["candidate_id"],
        "scientific_qc": "not_assessed",
        "warnings": warnings,
        "output_sha256": {
            "candidate_phases.csv": _sha256(phase_csv),
            "unmatched_peaks.csv": _sha256(unmatched_csv),
        },
    }
    serialized = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    candidate_json = target / "candidates.json"
    with candidate_json.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(serialized)

    return {
        "status": "completed",
        "engine": "dara",
        "output_dir": str(target),
        "candidates_json": str(candidate_json),
        "candidate_phases_csv": str(phase_csv),
        "unmatched_peaks_csv": str(unmatched_csv),
        "candidate_count": len(candidates),
        "scientific_qc": "not_assessed",
        "output_sha256": {
            "candidates.json": _sha256(candidate_json),
            "candidate_phases.csv": payload["output_sha256"]["candidate_phases.csv"],
            "unmatched_peaks.csv": payload["output_sha256"]["unmatched_peaks.csv"],
        },
    }


def review_phase_search(candidates_json_path: str | Path) -> dict[str, Any]:
    """Apply deterministic evidence-boundary checks; never confirm any phase."""
    source = Path(candidates_json_path).expanduser().resolve(strict=True)
    if not source.is_file():
        raise ValueError("candidates_json_path must be a JSON file")
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read candidates JSON: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("candidates"), list):
        raise ValueError("candidates JSON must contain a candidates array")

    warnings: list[str] = []
    reviews: list[dict[str, Any]] = []
    for candidate in payload["candidates"]:
        if not isinstance(candidate, dict):
            warnings.append("A malformed candidate record was found.")
            continue
        candidate_id = str(candidate.get("candidate_id") or "unnamed_candidate")
        if candidate.get("status") != "candidate":
            warnings.append(
                f"{candidate_id}: candidate status is not 'candidate'; phase confirmation is prohibited."
            )
        risk = candidate.get("risk_evidence") or {}
        unmatched = risk.get("unmatched_experimental_peaks") or []
        strong = []
        for peak in unmatched:
            if not isinstance(peak, dict):
                continue
            relative = _finite_or_none(peak.get("relative_intensity_pct"))
            if peak.get("is_high_intensity") is True or (
                relative is not None and relative >= _STRONG_PEAK_RELATIVE_INTENSITY_PCT
            ):
                strong.append(peak)
        positions = sorted({
            round(float(peak["two_theta_deg"]), 4)
            for peak in strong
            if _finite_or_none(peak.get("two_theta_deg")) is not None
        })
        if strong:
            position_text = ", ".join(f"{item:g}°" for item in positions) or "position unavailable"
            warnings.append(
                f"{candidate_id}: {len(strong)} high-intensity unmatched experimental "
                f"peak(s) at 2theta={position_text}; inspect possible impurity or omitted phase."
            )

        abnormal_widths = risk.get("abnormal_peak_widths") or []
        if abnormal_widths:
            warnings.append(
                f"{candidate_id}: {len(abnormal_widths)} peak(s) exceed the screening "
                f"FWHM threshold of {_ABNORMAL_FWHM_DEG:g} degree(s); inspect instrument "
                "broadening, overlap, crystallite size and strain."
            )
        abnormal_strains = risk.get("abnormal_lattice_strains_fraction") or []
        if abnormal_strains:
            warnings.append(
                f"{candidate_id}: {len(abnormal_strains)} lattice-strain value(s) exceed "
                f"{_ABNORMAL_LATTICE_STRAIN_FRACTION:.1%}; review CIF match and unit-cell refinement."
            )
        rwp = _finite_or_none(
            (candidate.get("supporting_evidence") or {}).get("rwp_pct")
        )
        if rwp is not None and rwp > 20.0:
            warnings.append(
                f"{candidate_id}: Rwp={rwp:.2f}% is high for this screening review; inspect model adequacy."
            )
        reviews.append({
            "candidate_id": candidate_id,
            "status": candidate.get("status"),
            "high_intensity_unmatched_peak_count": len(strong),
            "high_intensity_unmatched_peak_positions_2theta_deg": positions,
            "abnormal_peak_width_count": len(abnormal_widths),
            "abnormal_lattice_strain_count": len(abnormal_strains),
            "rwp_pct": rwp,
            "scientific_qc": "not_assessed",
        })

    return {
        "status": "review_required" if warnings else "review_no_automatic_flags",
        "scientific_qc": "not_assessed",
        "phase_assignments_confirmed": False,
        "candidate_count": len(payload["candidates"]),
        "candidate_reviews": reviews,
        "warnings": warnings,
        "review_method": "deterministic evidence-boundary checks; no LLM",
    }
