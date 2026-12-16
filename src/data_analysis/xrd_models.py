"""Typed, validated data contracts for the XRD phase-analysis subsystem.

These models describe inputs and results; they do not execute scientific engines
or promote a successful parse/refinement to scientific validation.
"""
from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, Sequence

_SHA256_LENGTH = 64


def _non_empty_string(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value.strip()


def _finite_number(value: Any, field_name: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a finite number")
    result = float(value)
    if not math.isfinite(result) or (positive and result <= 0):
        qualifier = "positive and finite" if positive else "finite"
        raise ValueError(f"{field_name} must be {qualifier}")
    return result


def _profile_file(value: str | Path | None, field_name: str) -> Path | None:
    if value is None:
        return None
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ValueError(f"{field_name} must be a non-empty file path when provided")
    path = Path(value).expanduser()
    if not path.exists() or not path.is_file():
        raise ValueError(f"{field_name} must reference an existing regular file")
    return path.resolve(strict=True)


@dataclass(frozen=True, slots=True)
class InputArtifact:
    """A source artifact locator bound to its content digest."""

    path: str
    sha256: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", _non_empty_string(self.path, "path"))
        digest = _non_empty_string(self.sha256, "sha256").lower()
        if len(digest) != _SHA256_LENGTH or any(ch not in "0123456789abcdef" for ch in digest):
            raise ValueError("sha256 must contain exactly 64 hexadecimal characters")
        object.__setattr__(self, "sha256", digest)


@dataclass(frozen=True, slots=True)
class InstrumentContext:
    """Explicit instrument facts; geometry and wavelength are never guessed."""

    wavelength_angstrom: float
    geometry: str
    instrument_profile_path: Path | str | None = None
    instrument_profile_calibrated: bool = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "wavelength_angstrom", _finite_number(
                self.wavelength_angstrom, "wavelength_angstrom", positive=True
            )
        )
        object.__setattr__(self, "geometry", _non_empty_string(self.geometry, "geometry"))
        profile = _profile_file(self.instrument_profile_path, "instrument_profile_path")
        object.__setattr__(self, "instrument_profile_path", profile)
        object.__setattr__(self, "instrument_profile_calibrated", profile is not None)


class CandidateStatus(str, Enum):
    CANDIDATE = "candidate"
    REVIEW_REQUIRED = "review_required"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    INDETERMINATE = "indeterminate"


@dataclass(frozen=True, slots=True)
class XRDPatternData:
    """An immutable one-dimensional diffraction pattern, preserving source order."""

    pattern_id: str
    x_values: tuple[float, ...]
    y_values: tuple[float, ...]
    axis_name: str
    signal_name: str
    axis_unit: str | None = None
    signal_unit: str | None = None
    wavelength_angstrom: float | None = None
    input_artifacts: tuple[InputArtifact, ...] = ()
    metadata: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "pattern_id", _non_empty_string(self.pattern_id, "pattern_id"))
        object.__setattr__(self, "axis_name", _non_empty_string(self.axis_name, "axis_name"))
        object.__setattr__(self, "signal_name", _non_empty_string(self.signal_name, "signal_name"))
        xs = tuple(_finite_number(v, "x_values[]") for v in self.x_values)
        ys = tuple(_finite_number(v, "y_values[]") for v in self.y_values)
        if len(xs) < 3 or len(xs) != len(ys):
            raise ValueError("x_values and y_values must have equal lengths of at least three")
        if any(right <= left for left, right in zip(xs, xs[1:])):
            raise ValueError("x_values must remain strictly increasing; implicit sorting is forbidden")
        object.__setattr__(self, "x_values", xs)
        object.__setattr__(self, "y_values", ys)
        if self.wavelength_angstrom is not None:
            object.__setattr__(
                self, "wavelength_angstrom", _finite_number(
                    self.wavelength_angstrom, "wavelength_angstrom", positive=True
                )
            )
        object.__setattr__(self, "input_artifacts", tuple(self.input_artifacts))
        object.__setattr__(self, "metadata", tuple((str(k), str(v)) for k, v in self.metadata))

    @classmethod
    def from_xrd_scan_dict(
        cls,
        scan_or_report: Mapping[str, Any],
        *,
        scan_id: str | None = None,
        csv_base_dir: str | Path | None = None,
    ) -> "XRDPatternData":
        """Adapt `parse_xrd_file` manifests or in-memory `parse_xrdml` scan records.

        For a multi-scan manifest, callers must identify `scan_id`. CSV manifests
        require `csv_base_dir` when `csv_path` is relative; source order is retained.
        """
        report: Mapping[str, Any] = scan_or_report
        scans_value = scan_or_report.get("scans")
        if isinstance(scans_value, Sequence) and not isinstance(scans_value, (str, bytes)):
            scans = [item for item in scans_value if isinstance(item, Mapping)]
            if scan_id is not None:
                matching = [item for item in scans if item.get("scan_id") == scan_id]
                if len(matching) != 1:
                    raise ValueError(f"scan_id {scan_id!r} did not identify exactly one scan")
                scan = matching[0]
            elif len(scans) == 1:
                scan = scans[0]
            else:
                raise ValueError("scan_id is required when an XRD report contains multiple scans")
        else:
            scan = scan_or_report

        axis_values = scan.get("axis_values")
        signal_values = scan.get("signal_values")
        artifact_path: str | None = None
        artifact_sha: str | None = None
        if axis_values is None or signal_values is None:
            csv_value = scan.get("csv_path")
            if not isinstance(csv_value, (str, Path)) or not str(csv_value).strip():
                raise ValueError("XRD scan needs axis_values/signal_values or a csv_path")
            csv_path = Path(csv_value).expanduser()
            if not csv_path.is_absolute():
                if csv_base_dir is None:
                    raise ValueError("csv_base_dir is required for a relative csv_path")
                csv_path = Path(csv_base_dir).expanduser() / csv_path
            csv_path = csv_path.resolve(strict=True)
            if not csv_path.is_file():
                raise ValueError("csv_path must reference a regular file")
            with csv_path.open("r", encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream)
                if not reader.fieldnames or len(reader.fieldnames) < 2:
                    raise ValueError("XRD    object.__setattr__(self, "x_values", xs)
        object.__setattr__(self, "y_values", ys)
        if self.wavelength_angstrom is not None:
            object.__setattr__(
                self, "wavelength_angstrom", _finite_number(
                    self.wavelength_angstrom, "wavelength_angstrom", positive=True
                )
            )
        object.__setattr__(self, "input_artifacts", tuple(self.input_artifacts))
        object.__setattr__(self, "metadata", tuple((str(k), str(v)) for k, v in self.metadata))

    @classmethod
    def from_xrd_scan_dict(
        cls,
        scan_or_report: Mapping[str, Any],
        *,
        scan_id: str | None = None,
        csv_base_dir: str | Path | None = None,
    ) -> "XRDPatternData":
        """Adapt `parse_xrd_file` manifests or in-memory `parse_xrdml` scan records.

        For a multi-scan manifest, callers must identify `scan_id`. CSV manifests
        require `csv_base_dir` when `csv_path` is relative; source order is retained.
        """
        report: Mapping[str, Any] = scan_or_report
        scans_value = scan_or_report.get("scans")
        if isinstance(scans_value, Sequence) and not isinstance(scans_value, (str, bytes)):
            scans = [item for item in scans_value if isinstance(item, Mapping)]
            if scan_id is not None:
                matching = [item for item in scans if item.get("scan_id") == scan_id]
                if len(matching) != 1:
                    raise ValueError(f"scan_id {scan_id!r} did not identify exactly one scan")
                scan = matching[0]
            elif len(scans) == 1:
                scan = scans[0]
            else:
                raise ValueError("scan_id is required when an XRD report contains multiple scans")
        else:
            scan = scan_or_report

        axis_values = scan.get("axis_values")
        signal_values = scan.get("signal_values")
        artifact_path: str | None = None
        artifact_sha: str | None = None
        if axis_values is None or signal_values is None:
            csv_value = scan.get("csv_path")
            if not isinstance(csv_value, (str, Path)) or not str(csv_value).strip():
                raise ValueError("XRD scan needs axis_values/signal_values or a csv_path")
            csv_path = Path(csv_value).expanduser()
            if not csv_path.is_absolute():
                if csv_base_dir is None:
                    raise ValueError("csv_base_dir is required for a relative csv_path")
                csv_path = Path(csv_base_dir).expanduser() / csv_path
            csv_path = csv_path.resolve(strict=True)
            if not csv_path.is_file():
                raise ValueError("csv_path must reference a regular file")
            with csv_path.open("r", encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream)
                if not reader.fieldnames or len(reader.fieldnames) < 2:
                    raise ValueError("XRD scan CSV must have at least two named columns")
                axis_column = reader.fieldnames[0]
                channels = scan.get("channels")
                signal_column = None
                if isinstance(channels, Sequence) and not isinstance(channels, (str, bytes)):
                    for channel in channels:
                        if isinstance(channel, Mapping) and channel.get("name") == scan.get("signal_name"):
                            signal_column = channel.get("csv_column")
                            break
                if signal_column not in reader.fieldnames:
                    requested = scan.get("signal_name")
                    signal_column = requested if requested in reader.fieldnames else reader.fieldnames[1]
                rows = list(reader)
            try:
                axis_values = [float(row[axis_column]) for row in rows]
                signal_values = [float(row[signal_column]) for row in rows]
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("XRD scan CSV contains missing or non-numeric values") from exc
            artifact_path = str(csv_path)
            output_hashes = report.get("output_hashes", {})
            if isinstance(output_hashes, Mapping):
                artifact_sha = output_hashes.get(str(scan.get("csv_path")))
                if artifact_sha stance(axis_values, (str, bytes)):
                raise ValueError("axis_values must be a numeric sequence")
            if not instance(signal_values, Sequence) or isinstance(signal_values, (str, bytes)):
                raise ValueError("signal_values must be a numeric sequence")

        if artifact_path is not None and artifact_sha is not None:
            artifacts = (InputArtifact(artifact_path, str(artifact_sha)),)
        else:
            artifacts = ()
        pattern_id = str(scan.get("scan_id") or scan.get("pattern_id") or "XRD-PATTERN-001"
        axis_name = scan.get("axis_name") or scan.get("axis_label") or "unknown"
        signal_name = scan.get("signal_name") or scan.get("signal_label") or "intensity"
        wavelength = scan.get("wavelength_angstrom")
        metadata = scan.get("metadata", {})
        metadata_items = tuple((str(k), str(v)) for k, v in metadata.items()) if isinstance(metadata, Mapping) else ()
        return cls(
            pattern_id=pattern_id,
            x_values=tuple(axis_values),
            y_values=tuple(signal_values),
            axis_name=str(axis_name),
            signal_name=str(signal_name),
            axis_unit=scan.get("axis_unit"),
            signal_unit=scan.get("signal_unit"),
            wavelength_angstrom=wavelength,
            input_artifacts=artifacts,
            metadata=metadata_items,
        )


@dataclass(frozen=True, slots=True)
class PhaseCandidate:
    phase_id: str
    formula: str
    candidate_status: CandidateStatus = CandidateStatus.CANDIDATE
    match_score: float | None = None
    reference_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "phase_id", _non_empty_string(self.phase_id, "phase_id"))
        object.__setattr__(self, "formula", _non_empty_string(self.formula, "formula"))
        try:
            status = CandidateStatus(self.candidate_status)
        except ValueError as exc:
            raise ValueError("candidate_status is not a supported state") from exc
        object.__setattr__(self, "candidate_status", status)
        if self.match_score is not None:
            score = _finite_number(self.match_score, "match_score")
            if score < 0:
                raise ValueError("match_score must be non-negative")
            object.__setattr__(self, "match_score", score)
        if self.reference_id is not None:
            object.__setattr__(self, "reference_id", _non_empty_string(self.reference_id, "reference_id"))


@dataclass(frozen=True, slots=True)
class PhaseSearchResult:
    pattern_id: str
    candidates: tuple[PhaseCandidate, ...]
    search_engine: str
    status: str = "completed"
    input_artifacts: tuple[InputArtifact, ...] = ()
    scientific_qc: str = "not_assessed"
    instrument_profile_calibrated: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "pattern_id", _non_empty_string(self.pattern_id, "pattern_id"))
        object.__setattr__(self, "search_engine", _non_empty_string(self.search_engine, "search_engine"))
        if self.status not in {"completed", "partial", "BLOCKED", "failed"}:
            raise ValueError("status must be completed, partial, BLOCKED or failed")
        if self.scientific_qc != "not_assessed":
            raise ValueError("scientific_qc must remain 'not_assessed' at this contract stage")
        if type(self.instrument_profile_calibrated) is not bool:
            raise ValueError("instrument_profile_calibrated must be a boolean")
        object.__setattr__(self, "candidates", tuple(self.candidates))
        object.__setattr__(self, "input_artifacts", tuple(self.input_artifacts))


class ProfileMode(str, Enum):
    FAST = "fast"
    BALANCED = "balanced"
    HIGH_ACCURACY = "high_accuracy"


@dataclass(frozen=True, slots=True)
class RefinementConfig:
    profile_mode: ProfileMode = ProfileMode.BALANCED
    instrument_profile_path: Path | str | None = None
    max_cycles: int = 20
    convergence_tolerance: float = 1e-6
    background_model: str = "chebyshev"
    peak_shape: str = "pseudo_voigt"
    instrument_profile_calibrated: bool = field(init=False)

    def __post_init__(self) -> None:
        try:
            mode = ProfileMode(self.profile_mode)
        except ValueError as exc:
            raise ValueError("profile_mode must be fast, balanced or high_accuracy") from exc
        object.__setattr__(self, "profile_mode", mode)
        if type(self.max_cycles) is not int or self.max_cycles < 1:
            raise ValueError("max_cycles must be a positive integer")
        tolerance = _finite_number(self.convergence_tolerance, "convergence_tolerance", positive=True)
        object.__setattr__(self, "convergence_tolerance", tolerance)
        object.__setattr__(self, "background_model", _non_empty_string(self.background_model, "background_model"))
        object.__setattr__(self, "peak_shape", _non_empty_string(self.peak_shape, "peak_shape"))
        profile = _profile_file(self.instrument_profile_path, "instrument_profile_path")
        if mode is ProfileMode.HIGH_ACCURACY and profile is None:
            raise ValueError("high_accuracy profile_mode requires a valid instrument_profile_path")
        object.__setattr__(self, "instrument_profile_path", profile)
        object.__setattr__(self, "instrument_profile_calibrated", profile is not None)


@dataclass(frozen=True, slots=True)
class RefinementStageRecord:
    stage: str
    status: str
    cycle: int
    objective_value: float | None = None
    message: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "stage", _non_empty_string(self.stage, "stage"))
        object.__setattr__(self, "status", _non_empty_string(self.status, "status"))
        if type(self.cycle) is not int or self.cycle < 0:
            raise ValueError("cycle must be a non-negative integer")
        if self.objective_value is not None:
            object.__setattr__(self, "objective_value", _finite_number(self.objective_value, "objective_value"))
        if self.message is not None:
            object.__setattr__(self, "message", str(self.message))


@dataclass(frozen=True, slots=True)
class RefinementResult:
    pattern_id: str
    engine: str
    status: str
    profile_mode: ProfileMode
    stages: tuple[RefinementStageRecord, ...] = ()
    input_artifacts: tuple[InputArtifact, ...] = ()
    instrument_profile_calibrated: bool = False
    scientific_qc: str = "not_assessed"

    def __post_init__(self) -> None:
        object.__setattr__(self, "pattern_id", _non_empty_string(self.pattern_id, "pattern_id"))
        object.__setattr__(self, "engine", _non_empty_string(self.engine, "engine"))
        if self.status not in {"completed", "partial", "BLOCKED", "failed"}:
            raise ValueError("status must be completed, partial, BLOCKED or failed")
        object.__setattr__(self, "profile_mode", ProfileMode(self.profile_mode))
        if self.profile_mode is ProfileMode.HIGH_ACCURACY and not self.instrument_profile_calibrated:
            raise ValueError("high_accuracy refinement results require instrument profile calibration")
        if type(self.instrument_profile_calibrated) is not bool:
            raise ValueError("instrument_profile_calibrated must be a boolean")
        if self.scientific_qc != "not_assessed":
            raise ValueError("scientific_qc must remain 'not_assessed' at this contract stage")
        object.__setattr__(self, "stages", tuple(self.stages))
        object.__setattr__(self, "input_artifacts", tuple(self.input_artifacts))


@dataclass(frozen=True, slots=True)
class QPAEntry:
    phase_id: str
    formula: str
    weight_percent: float
    uncertainty_percent: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "phase_id", _non_empty_string(self.phase_id, "phase_id"))
        object.__setattr__(self, "formula", _non_empty_string(self.formula, "formula"))
        weight = _finite_number(self.weight_percent, "weight_percent")
        if not 0 <= weight <= 100:
            raise ValueError("weight_percent must be between 0 and 100")
        object.__setattr__(self, "weight_percent", weight)
        if self.uncertainty_percent is not None:
            uncertainty = _finite_number(self.uncertainty_percent, "uncertainty_percent")
            if uncertainty < 0:
                raise ValueError("uncertainty_percent must be non-negative")
            object.__setattr__(self, "uncertainty_percent", uncertainty)


@dataclass(frozen=True, slots=True)
class QPAResult:
    pattern_id: str
    phases: tuple[QPAEntry, ...]
    crystalline_only_basis: bool = True
    internal_standard_artifact: InputArtifact | None = None
    amorphous_content_assessed: bool = False
    input_artifacts: tuple[InputArtifact, ...] = ()
    scientific_qc: str = "not_assessed"

    def __post_init__(self) -> None:
        object.__setattr__(self, "pattern_id", _non_empty_string(self.pattern_id, "pattern_id"))artial", "BLOCKED", "failed"}:
            raise ValueError("status must be completed, partial, BLOCKED or failed")
        object.__setattr__(self, "profile_mode", ProfileMode(self.profile_mode))
        if self.profile_mode is ProfileMode.HIGH_ACCURACY and not self.instrument_profile_calibrated:
            raise ValueError("high_accuracy refinement results require instrument profile calibration")
        if type(self.instrument_profile_calibrated) is not bool:
            raise ValueError("instrument_profile_calibrated must be a boolean")
        if self.scientific_qc != "not_assessed":
            raise ValueError("scientific_qc must remain 'not_assessed' at this contract stage")
        object.__setattr__(self, "stages", tuple(self.stages))
        object.__setattr__(self, "input_artifacts", tuple(self.input_artifacts))


@dataclass(frozen=True, slots=True)
class QPAEntry:
    phase_id: str
    formula: str
    weight_percent: float
    uncertainty_percent: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "phase_id", _non_empty_string(self.phase_id, "phase_id"))
        object.__setattr__(self, "formula", _non_empty_string(self.formula, "formula"))
        weight = _finite_number(self.weight_percent, "weight_percent")
        if not 0 <= weight <= 100:
            raise ValueError("weight_percent must be between 0 and 100")
        object.__setattr__(self, "weight_percent", weight)
        if self.uncertainty_percent is not None:
            uncertainty = _finite_number(self.uncertainty_percent, "uncertainty_percent")
            if uncertainty < 0:
                raise ValueError("uncertainty_percent must be non-negative")
            object.__setattr__(self, "uncertainty_percent", uncertainty)


@dataclass(frozen=True, slots=True)
class QPAResult:
    pattern_id: str
    phases: tuple[QPAEntry, ...]
    crystalline_only_basis: bool = True
    internal_standard_artifact: InputArtifact | None = None
    amorphous_content_assessed: bool = False
    input_artifacts: tuple[InputArtifact, ...] = ()
    scientific_qc: str = "not_assessed"

    def __post_init__(self) -> None:
        object.__setattr__(self, "pattern_id", _non_empty_string(self.pattern_id, "pattern_id"))))
        if self.crystalline_only_basis is not True:
            raise ValueError("QPA results in this contract must be on a crystalline-only basis")
        if self.internal_standard_artifact is None and self.amorphous_content_assessed:
            raise ValueError("amorphous_content_assessed cannot be true without an internal standard")
        if type(self.amorphous_content_assessed) is not bool:
            raise ValueError("amorphous_content_assessed must be a boolean")
        if self.scientific_qc != "not_assessed":
            raise ValueError("scientific_qc must remain 'not_assessed' at this contract stage")
        object.__setattr__(self, "phases", tuple(self.phases))
        object.__setattr__(self, "input_artifacts", tuple(self.input_artifacts))


class FindingSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class DiagnosticFinding:
    code: str
    severity: FindingSeverity
    message: str
    evidence: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", _non_empty_string(self.code, "code"))
        object.__setattr__(self, "message", _non_empty_string(self.message, "message"))
        object.__setattr__(self, "severity", FindingSeverity(self.severity))
        if self.evidence is not None:
            object.__setattr__(self, "evidence", str(self.evidence))


@dataclass(frozen=True, slots=True)
class RefinementDiagnostics:
    pattern_id: str
    findings: tuple[DiagnosticFinding, ...]
    scientific_qc: str = "not_assessed"
    input_artifacts: tuple[InputArtifact, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "pattern_id", _non_empty_string(self.pattern_id, "pattern_id"))
        if self.scientific_qc != "not_assessed":
            raise ValueError("scientific_qc must remain 'not_assessed' at this contract stage")
        object.__setattr__(self, "findings", tuple(self.findings))
        object.__setattr__(self, "input_artifacts", tuple(self.input_artifacts))
