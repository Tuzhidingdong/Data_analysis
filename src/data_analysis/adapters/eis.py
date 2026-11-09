"""Contract adapter for existing generic-table and Gamry EIS parsing."""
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
from data_analysis.eis import parse_eis

ADAPTER_ID = "stdlib.eis-table"
ADAPTER_VERSION = "1.0.0"


class EisAdapter:
    """Wrap parsing only; fitting and plotting remain separately requested operations."""

    descriptor = AdapterDescriptor(
        adapter_id=ADAPTER_ID,
        adapter_version=ADAPTER_VERSION,
        supported_format_ids=("gamry_dta", "generic_eis_table"),
        required_dependencies=(),
        capabilities=("parse_eis_table", "canonicalize_impedance_units", "preserve_source_order"),
        validation_assurance="unverified",
        limitations=(
            "Gamry DTA support is restricted to the recognized ASCII EIS data object.",
            "Generic headerless tables require explicit column mapping, units and imaginary sign convention.",
            "No area normalization, smoothing, sorting, outlier removal or Kramers-Kronig validation is performed.",
            "Equivalent-circuit fitting, DRT and plotting are not part of parsing.",
        ),
    )

    def check_capability(self) -> CapabilityCheck:
        return CapabilityCheck(
            adapter_id=ADAPTER_ID,
            available=True,
            reason="EIS parsing uses the Python standard library; fitting and plotting extras are not required.",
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
        frequency_column: str | int | None = None,
        z_real_column: str | int | None = None,
        z_imag_column: str | int | None = None,
        delimiter: str | None = None,
        has_header: bool | None = None,
        skip_rows: int = 0,
        frequency_unit: str = "auto",
        impedance_unit: str = "auto",
        imaginary_convention: str = "auto",
        source_artifact_id: str | None = None,
    ) -> ParseResult:
        source_path = Path(source).expanduser().resolve()
        output_root = Path(output_dir).expanduser().resolve()
        report: dict[str, Any] = parse_eis(
            source_path,
            output_root,
            frequency_column=frequency_column,
            z_real_column=z_real_column,
            z_imag_column=z_imag_column,
            delimiter=delimiter,
            has_header=has_header,
            skip_rows=skip_rows,
            frequency_unit=frequency_unit,
            impedance_unit=impedance_unit,
            imaginary_convention=imaginary_convention,
            source_artifact_id=source_artifact_id,
        )
        format_id = report.get("format_id")
        if format_id not in self.descriptor.supported_format_ids:
            raise ValueError(f"EIS parser returned unsupported format ID: {format_id!r}")
        output_names = ("eis_spectrum.csv", "eis_parse_report.json")
        outputs = tuple(
            OutputArtifact(
                path=name,
                sha256=self._sha256(output_root / name),
                media_type="text/csv" if name.endswith(".csv") else "application/json",
            )
            for name in output_names
        )
        metadata = {
            "format_id": format_id,
            "point_count": report["point_count"],
            "frequency_min_hz": report["frequency_min_hz"],
            "frequency_max_hz": report["frequency_max_hz"],
            "frequency_order": report["frequency_order"],
            "duplicate_frequency_count": report["duplicate_frequency_count"],
            "column_mapping": report["column_mapping"],
            "frequency_unit_input": report["frequency_unit_input"],
            "impedance_unit_input": report["impedance_unit_input"],
            "imaginary_convention_input": report["imaginary_convention_input"],
            "normalized_csv_path": report["normalized_csv_path"],
            "limitations": report["limitations"],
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
