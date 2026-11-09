"""Contract adapter for the existing conservative delimited-table parser."""
from __future__ import annotations

import hashlib
from pathlib import Path

from data_analysis.core.contracts import (
    AdapterDescriptor,
    CapabilityCheck,
    OutputArtifact,
    ParseResult,
)
from data_analysis.tabular import parse_delimited_table

ADAPTER_ID = "stdlib.delimited-table"
ADAPTER_VERSION = "1.0.0"


class TabularAdapter:
    """Wrap the established parser without changing its parsing semantics."""

    descriptor = AdapterDescriptor(
        adapter_id=ADAPTER_ID,
        adapter_version=ADAPTER_VERSION,
        supported_format_ids=("delimited_text",),
        required_dependencies=(),
        capabilities=("parse_delimited_table", "streaming_numeric_summary"),
        validation_assurance="unverified",
        limitations=(
            "Generic delimited text only; vendor-specific semantics are not inferred.",
            "Column units and scientific meaning are not inferred.",
            "Delimiter and header detection are heuristic; inspect the parse metadata.",
            "No source row locators are emitted by the legacy parser.",
        ),
    )

    def check_capability(self) -> CapabilityCheck:
        # The wrapped implementation uses only Python's standard library.
        return CapabilityCheck(
            adapter_id=ADAPTER_ID,
            available=True,
            reason="Python standard library parser; no optional dependency required.",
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
        encoding: str | None = None,
        decimal_comma: bool = False,
        source_artifact_id: str | None = None,
    ) -> ParseResult:
        source_path = Path(source).expanduser().resolve()
        output_root = Path(output_dir).expanduser().resolve()
        summary = parse_delimited_table(
            source_path,
            output_root,
            encoding=encoding,
            decimal_comma=decimal_comma,
            source_artifact_id=source_artifact_id,
        )

        output_names = ["table.csv", "dataset.json"]
        if summary.get("preamble_path"):
            output_names.append(summary["preamble_path"])
        outputs = tuple(
            OutputArtifact(
                path=name,
                sha256=self._sha256(output_root / name),
                media_type="text/csv" if name.endswith(".csv") else "application/json"
                if name.endswith(".json") else "text/plain",
            )
            for name in output_names
        )

        warnings = list(summary.get("warnings", []))
        if summary.get("decimal_comma_candidate") and not summary.get("decimal_comma_applied"):
            warnings.append(
                "Comma-decimal values were detected as a candidate but were not converted; "
                "set decimal_comma=True only when this convention is confirmed."
            )
        status = "partial" if summary.get("irregular_row_count", 0) else "parsed"
        metadata = {
            "dataset_id": summary["dataset_id"],
            "row_count": summary["row_count"],
            "delimiter": summary["delimiter"],
            "encoding": summary["encoding"],
            "has_header": summary["has_header"],
            "decimal_comma_candidate": summary["decimal_comma_candidate"],
            "decimal_comma_applied": summary["decimal_comma_applied"],
            "irregular_row_count": summary["irregular_row_count"],
            "columns": summary["columns"],
            "normalized_table_path": summary["normalized_table_path"],
            "preamble_path": summary["preamble_path"],
            "note": summary["note"],
        }
        return ParseResult(
            adapter_id=ADAPTER_ID,
            adapter_version=ADAPTER_VERSION,
            status=status,
            assurance="unverified",
            source_artifact_ids=(source_artifact_id,) if source_artifact_id else (),
            source_sha256=(summary["source_sha256"],),
            outputs=outputs,
            metadata=metadata,
            warnings=tuple(warnings),
            diagnostics=(),
        )
