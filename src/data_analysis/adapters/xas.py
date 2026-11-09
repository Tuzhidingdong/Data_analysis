"""Contract adapter for the existing XDI spectrum reader."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from data_analysis.core.contracts import (
    AdapterDescriptor,
    CapabilityCheck,
    OutputArtifact,
    ParseResult,
)
from data_analysis.xas import write_xdi_outputs

ADAPTER_ID = "stdlib.xdi"
ADAPTER_VERSION = "1.0.0"


class XasAdapter:
    """Wrap XDI parsing and normalized columnar export; no XANES normalization."""

    descriptor = AdapterDescriptor(
        adapter_id=ADAPTER_ID,
        adapter_version=ADAPTER_VERSION,
        supported_format_ids=("xdi",),
        required_dependencies=(),
        capabilities=("parse_xdi", "export_columnar_spectrum", "preserve_xdi_metadata"),
        validation_assurance="unverified",
        limitations=(
            "Supports XDI text spectra only; Athena project and beamline HDF5/NeXus are not included.",
            "XDI energy axes must be strictly increasing; no sorting is performed.",
            "XANES normalization is a separate explicit operation with researcher-supplied windows.",
            "No EXAFS background removal, spline fitting, Fourier transform or shell fitting is performed.",
        ),
    )

    def check_capability(self) -> CapabilityCheck:
        return CapabilityCheck(
            adapter_id=ADAPTER_ID,
            available=True,
            reason="XDI parser uses the Python standard library.",
        )

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    def parse(
        self,
        source: str | Path,
        output_dir: str | Path,
        *,
        source_artifact_id: str | None = None,
    ) -> ParseResult:
        source_path = Path(source).expanduser().resolve()
        output_root = Path(output_dir).expanduser().resolve()
        report: dict[str, Any] = write_xdi_outputs(source_path, output_root)
        if report.get("format_id") != "xdi":
            raise ValueError(f"XDI parser returned unexpected format ID: {report.get('format_id')!r}")
        output_names = ("spectrum.csv", "xdi_metadata.json")
        outputs = tuple(
            OutputArtifact(
                path=name,
                sha256=self._sha256(output_root / name),
                media_type="text/csv" if name.endswith(".csv") else "application/json",
            )
            for name in output_names
        )
        metadata = {
            "format_id": report["format_id"],
            "xdi_version": report.get("xdi_version"),
            "row_count": report.get("row_count"),
            "column_labels": report.get("column_labels", []),
            "instrument_metadata": report.get("metadata", {}),
            "comments": report.get("comments", []),
        }
        return ParseResult(
            adapter_id=ADAPTER_ID,
            adapter_version=ADAPTER_VERSION,
            status="parsed",
            assurance="unverified",
            source_artifact_ids=(source_artifact_id,) if source_artifact_id else (),
            source_sha256=(report["source_sha256"],),
            outputs=outputs,
            metadata=metadata,
            warnings=tuple(report.get("warnings", [])),
        )
