from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from data_analysis.adapters.tabular import TabularAdapter
from data_analysis.core.contracts import to_dict
from data_analysis.tabular import parse_delimited_table


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_tabular_adapter_preserves_legacy_outputs_and_provenance(tmp_path: Path):
    source = tmp_path / "sample.csv"
    source.write_text("potential_V,current_mA\n1.0,0.2\n2.0,0.4\n", encoding="utf-8")
    legacy_dir = tmp_path / "legacy"
    adapter_dir = tmp_path / "adapter"

    legacy = parse_delimited_table(source, legacy_dir, source_artifact_id="ART-001")
    result = TabularAdapter().parse(source, adapter_dir, source_artifact_id="ART-001")

    assert result.status == "parsed"
    assert result.assurance == "unverified"
    assert result.source_artifact_ids == ("ART-001",)
    assert result.source_sha256 == (legacy["source_sha256"],)
    assert (legacy_dir / "table.csv").read_bytes() == (adapter_dir / "table.csv").read_bytes()
    assert json.loads((legacy_dir / "dataset.json").read_text()) == json.loads(
        (adapter_dir / "dataset.json").read_text()
    )
    assert {item.path for item in result.outputs} == {"table.csv", "dataset.json"}
    assert all(item.sha256 == _sha256(adapter_dir / item.path) for item in result.outputs)
    json.dumps(to_dict(result))


def test_tabular_adapter_marks_irregular_rows_partial(tmp_path: Path):
    source = tmp_path / "irregular.csv"
    source.write_text("x,y\n1,2\n3,4,5\n", encoding="utf-8")
    result = TabularAdapter().parse(source, tmp_path / "derived")
    assert result.status == "partial"
    assert result.metadata["irregular_row_count"] == 1
    assert result.warnings


def test_tabular_adapter_does_not_apply_decimal_comma_implicitly(tmp_path: Path):
    source = tmp_path / "decimal.csv"
    source.write_text("Voltage;Current\n1,2;0,5\n2,4;0,8\n", encoding="utf-8")
    result = TabularAdapter().parse(source, tmp_path / "derived")
    assert result.metadata["decimal_comma_candidate"] is True
    assert result.metadata["decimal_comma_applied"] is False
    assert any("were detected as a candidate" in warning for warning in result.warnings)


def test_tabular_adapter_capability_is_dependency_free():
    check = TabularAdapter().check_capability()
    assert check.available is True
    assert check.adapter_id == TabularAdapter.descriptor.adapter_id
