"""Contract adapter for the existing 1D XRDML and generic XY parsers."""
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
from data_analysis.xrd import parse_xrd_file

ADAPTER_ID = "stdlib.xrd-1d"
ADAPTER_VERSION = "1.0.0"


class XrdAdapter:
    """Wrap established XRDML/XY parsing without changing its calculations."""

    descriptor = AdapterDescriptor(
        adapter_id=ADAPTER_ID,
        adapter_version=ADAPTER_VERSION,
        supported_format_ids=("panalytical_xrdml", "generic_xrd_xy"),
        required_dependencies=(),
        capabilities=("parse_1d_xrdml", "parse_generic_xy", "multi_scan_export"),
        validation_assurance="unverified",
        limitations=(
            "XRDML support is limited to 1D scans; 2D detector frames are not decoded.",
            "Generic XY parsing requires a monotonic increasing x-axis; no sorting is performed.",
            "Malformed generic XY rows are skipped and reported; inspect the partial status.",
            "Phase identification, background subtraction and profile fitting are not included.",
            "No vendor-specific Bruker RAW/BRML or Rigaku RAS/RASX decoding is claimed.",
        ),
    )

    def check_capability(self) -> CapabilityCheck:
        return CapabilityCheck(
            adapter_id=ADAPTER_ID,
            available=True,
            reason="XRDML and generic XY parser use the Python standard library.",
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
        delimiter: str | None = None,
        has_header: bool | None = None,
        x_column: int | str = 0,
        y_column: int | str = 1,
        skip_rows: int = 0,
        source_artifact_id: str | None = None,
    ) -> ParseResult:
        source_path = Path(source).expanduser().resolve()
        output_root = Path(output_dir).expanduser().resolve()
        report: dict[str, Any] = parse_xrd_file(
            source_path,
            output_root,
            delimiter=delimiter,
            has_header=has_header,
            x_column=x_column,
            y_column=y_column,
            skip_rows=skip_rows,
        )
        format_id = report.get("format_id")
        if format_id not in self.descriptor.supported_format_ids:
            raise ValueError(f"XRD parser returned unsupported format ID: {format_id!r}")

        scan_records = report.get("scans", [])
        output_names = [item["csv_path"] for item in scan_records]
        output_names.append("xrd_scans.json")
        outputs = tuple(
            OutputArtifact(
                path=name,
                sha256=self._sha256(output_root / name),
                media_type="application/json" if name.endswith(".json") else "text/csv",
            )
            for name in output_names
        )
        malformed = report.get("malformed_rows") or []
        warnings = list(report.get("warnings") or [])
        if malformed:
            warnings.append(
                f"{len(malformed)} malformed XY row(s) were skipped; inspect malformed_rows in xrd_scans.json."
            )
        source_hash = report.get("source_sha256") or self._sha256(source_path)
        metadata = {
            "format_id": format_id,
            "scan_count": report.get("scan_count", report.get("output_scan_count", len(scan_records))),
            "output_scan_count": report.get("output_scan_count", len(scan_records)),
            "scans": scan_records,
            "malformed_rows": malformed,
            "limitations": report.get("limitations", []),
        }
        locators = tuple(
            {
                "kind": "scan",
                "measurement_index": item.get("measurement_index"),
                "scan_index": item.get("scan_index"),
                "scan_id": item.get("scan_id"),
                "point_count": item.get("point_count"),
            }
            for item in scan_records
        )
        return ParseResult(
            adapter_id=ADAPTER_ID,
            adapter_version=ADAPTER_VERSION,
            status="partial" if malformed else "parsed",
            assurance="unverified",
            source_artifact_ids=(source_artifact_id,) if source_artifact_id else (),
            source_sha256=(source_hash,),
            outputs=outputs,
            metadata=metadata,
            source_locators=locators,
            warnings=tuple(warnings),
        )
