from __future__ import annotations

import json
from pathlib import Path

from data_analysis.core.registry import validate_registry_document, validate_registry_directory


def test_repository_registries_pass_structural_validation():
    root = Path(__file__).resolve().parents[1] / "registries"
    result = validate_registry_directory(root)
    assert result["valid"], result["errors"]
    assert result["counts"] == {"formats": 58, "readers": 38, "operations": 27}
    # External candidates and capability labels are warnings, not fatal errors.
    assert result["warnings"]


def test_duplicate_registry_ids_are_rejected():
    document = {
        "registry_version": "1.0.0",
        "formats": [
            {"format_id": "csv", "family": "tabular", "adapter_status": "implemented"},
            {"format_id": "csv", "family": "tabular", "adapter_status": "candidate"},
        ],
    }
    errors = validate_registry_document("formats", document)
    assert any("duplicate format_id csv" in error for error in errors)


def test_registry_schema_files_are_valid_json():
    root = Path(__file__).resolve().parents[1] / "schemas"
    for name in (
        "format_registry.schema.json",
        "reader_registry.schema.json",
        "operation_registry.schema.json",
    ):
        schema = json.loads((root / name).read_text(encoding="utf-8"))
        assert schema["$schema"].endswith("2020-12/schema")
        assert schema["type"] == "object"


def test_non_object_registry_root_is_reported_without_crashing(tmp_path: Path):
    (tmp_path / "formats.json").write_text("[]", encoding="utf-8")
    (tmp_path / "readers.json").write_text(
        json.dumps({"registry_version": "1.0.0", "readers": []}), encoding="utf-8"
    )
    (tmp_path / "operations.json").write_text(
        json.dumps({"registry_version": "1.0.0", "operations": []}), encoding="utf-8"
    )
    result = validate_registry_directory(tmp_path)
    assert result["valid"] is False
    assert any("root must be a JSON object" in error for error in result["errors"])
