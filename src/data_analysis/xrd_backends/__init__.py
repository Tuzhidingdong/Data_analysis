"""Optional backend contracts and shared safety helpers for XRD engines."""

from .protocols import (
    Diffraction2DReductionBackend,
    PhaseSearchBackend,
    RefinementBackend,
    StructureSimulatorBackend,
    build_blocked_result,
    ensure_xrd_output_dir_clean,
    sha256_file,
)

__all__ = [
    "Diffraction2DReductionBackend",
    "PhaseSearchBackend",
    "RefinementBackend",
    "StructureSimulatorBackend",
    "build_blocked_result",
    "ensure_xrd_output_dir_clean",
    "sha256_file",
]
