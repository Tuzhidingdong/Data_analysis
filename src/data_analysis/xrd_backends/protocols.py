"""Fine-grained optional XRD backend protocols and shared safety utilities."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from ..xrd_models import (
    InstrumentContext,
    PhaseSearchResult,
    RefinementConfig,
    RefinementDiagnostics,
    RefinementResult,
    XRDPatternData,
)


@runtime_checkable
class StructureSimulatorBackend(Protocol):
    """Backend that simulates diffraction patterns from explicit structures."""

    @property
    def engine_name(self) -> str: ...

    def simulate_pattern(
        self,
        structure: Any,
        instrument: InstrumentContext,
        *,
        parameters: Mapping[str, Any] | None = None,
    ) -> XRDPatternData: ...


@runtime_checkable
class PhaseSearchBackend(Protocol):
    """Backend that proposes phases; it cannot confirm candidate identity."""

    @property
    def engine_name(self) -> str: ...

    def search_phases(
        self,
        pattern: XRDPatternData,
        instrument: InstrumentContext,
        *,
        parameters: Mapping[str, Any] | None = None,
    ) -> PhaseSearchResult: ...


@runtime_checkable
class RefinementBackend(Protocol):
    """Backend that performs profile refinement and returns diagnostics separately."""

    @property
    def engine_name(self) -> str: ...

    def refine(
        self,
        pattern: XRDPatternData,
        phases: Sequence[str],
        instrument: InstrumentContext,
        config: RefinementConfig,
    ) -> tuple[RefinementResult, RefinementDiagnostics]: ...


@runtime_checkable
class Diffraction2DReductionBackend(Protocol):
    """Backend that reduces area-detector frames to a declared 1-D pattern."""

    @property
    def engine_name(self) -> str: ...

    def reduce_frames(
        self,
        frame_paths: Sequence[str | Path],
        calibration: Mapping[str, Any],
        *,
        parameters: Mapping[str, Any] | None = None,
    ) -> XRDPatternData: ...


def build_blocked_result(
    engine: str,
    dependency: str,
    install_extra: str,
    reason: str,
    *,
    reason_code: str = "tool_unavailable",
) -> dict[str, str]:
    """Return a consistent, machine-readable BLOCKED result for an unavailable tool."""
    fields = {
        "engine": engine,
        "dependency": dependency,
        "install_extra": install_extra,
        "reason": reason,
        "reason_code": reason_code,
    }
    if any(not isinstance(value, str) or not value.strip() for value in fields.values()):
        raise ValueError("BLOCKED result fields must be non-empty strings")
    return {
        "status": "BLOCKED",
        **{key: value.strip() for key, value in fields.items()},
        "dependency_install": f"python -m pip install -e '.[{install_extra.strip()}]'",
    }


def ensure_xrd_output_dir_clean(
    output_dir: str | Path,
    expected_files: Sequence[str | Path],
) -> Path:
    """Fail before running an engine if any standardized output would be overwritten.

    Expected paths must be relative to ``output_dir`` and may not escape it.
    The directory is not created by this preflight check.
    """
    target = Path(output_dir).expanduser().resolve()
    if target.exists() and not target.is_dir():
        raise NotADirectoryError(f"XRD output path is not a directory: {target}")
    collisions: list[str] = []
    for raw_name in expected_files:
        relative = Path(raw_name)
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise ValueError("expected_files must contain safe relative paths")
        candidate = target / relative
        if candidate.exists():
            collisions.append(str(relative))
    if collisions:
        joined = ", ".join(sorted(collisions))
        raise FileExistsError(f"refusing to overwrite existing XRD output(s): {joined}")
    return target


def sha256_file(path: str | Path) -> str:
    """Compute a file SHA-256 digest using bounded-memory streaming reads."""
    source = Path(path).expanduser().resolve(strict=True)
    if not source.is_file():
        raise ValueError(f"SHA-256 input is not a regular file: {source}")
    digest = hashlib.sha256()
    with source.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
