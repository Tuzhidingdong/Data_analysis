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
        object.__setattr__(self, "instrument_profile_calibr