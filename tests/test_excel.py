from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

import pytest
from jsonschema import Draft202012Validator
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.comments import Comment
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.table import Table, TableStyleInfo

from data_analysis.artifact_store import resolve_artifact_path
from data_analysis.evidence import build_evidence_package
from data_analysis.excel import (
    analyze_parsed_region,
    inspect_to_directory,
    inspect_workbook,
    parse_registered_workbook,
    run_scientific_workflow,
)
from data_analysis.register import register_inputs


def _make_workbook(path: Path, *, body_merge: bool = False, formula_in_measurement: bool = False) -> Path:
    workbook = Workbook()
    ws = workbook.active
    ws.title = "Measurements"

    ws.merge_cells("A1:A2")
    ws["A1"] = "Sample"
    ws.merge_cells("B1:C1")
    ws["B1"] = "Condition"
    ws["B2"] = "Temperature (°C)"
    ws["C2"] = "pH"
    ws.merge_cells("D1:D2")
    ws["D1"] = "Time (h)"
    ws.merge_cells("E1:E2")
    ws["E1"] = "Response (a.u.)"
    ws.merge_cells("F1:F2")
    ws["F1"] = "Replicate"
    ws.merge_cells("G1:G2")
    ws["G1"] = "Acquisition date"

    values = [
        ["S1", 25, 7.0, 0, 1.0, "r1", datetime(2025, 1, 1)],
        ["S1", 25, 7.0, 1, None, "r2", datetime(2025, 1, 2)],
        ["S2", 40, 6.5, 0, "bad", "r1", datetime(2025, 1, 3)],
        ["S2", 40, 6.5, 1, 1.5, "r2", datetime(2025, 1, 4)],
    ]
    for row_index, row in enumerate(values, start=3):
        for col_index, value in enumerate(row, start=1):
            ws.cell(row_index, col_index, value)
    if body_merge:
        ws.merge_cells("A3:A4")
        ws["A3"] = "S1"
    if formula_in_measurement:
        ws["E6"] = "=1+0.5"
    else:
        ws["H3"] = "=SUM(E3:E6)"
    ws.row_dimensions[4].hidden = True
    ws.column_dimensions["G"].hidden = True
    ws["A9"] = "Notes"
    ws["B9"] = "Separate region candidate"
    ws.sheet_state = "visible"

    hidden = workbook.create_sheet("HiddenMeasurements")
    hidden["A1"] = "Hidden title"
    hidden["A2"] = "value"
    hidden["A3"] = 42
    hidden.sheet_state = "hidden"

    table_ws = workbook.create_sheet("TableData")
    table_ws.append(["Category", "Value"])
    table_ws.append(["control", 1])
    table_ws.append(["test", 2])
    table = Table(displayName="SyntheticTable", ref="A1:B3")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
    table_ws.add_table(table)

    workbook.defined_names.add(
        DefinedName("MeasurementValues", attr_text="'Measurements'!$E$3:$E$6")
    )
    workbook.save(path)
    return path


def _inject_formula_cache(path: Path, cell_reference: str, cached_value: str) -> None:
    """Create a deterministic OOXML fixture with a formula and its cached result."""
    namespace = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ET.register_namespace("", namespace)
    source_zip = path.with_suffix(".source.zip")
    with zipfile.ZipFile(path, "r") as original, zipfile.ZipFile(
        source_zip, "w", compression=zipfile.ZIP_DEFLATED
    ) as updated:
        for item in original.infolist():
            payload = original.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                root = ET.fromstring(payload)
                cell = root.find(f".//{{{namespace}}}c[@r='{cell_reference}']")
                if cell is None:
                    raise AssertionError(f"formula cell {cell_reference} is missing")
                value = cell.find(f"{{{namespace}}}v")
                if value is None:
                    value = ET.SubElement(cell, f"{{{namespace}}}v")
                value.text = cached_value
                payload = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            updated.writestr(item, payload)
    source_zip.replace(path)


def _register(tmp_path: Path, workbook_path: Path) -> tuple[Path, str, dict]:
    project = tmp_path / "project"
    manifest = register_inputs(project, workbook_path, source_class="instrument_export")
    artifact_id = manifest["artifact_ids"][0]
    record = json.loads((project / "registry" / "artifacts" / f"{artifact_id}.json").read_text(encoding="utf-8"))
    return project, artifact_id, record


def _mapping(record: dict, *, formula_policy: str = "exclude", body_fill: bool = False) -> dict:
    region = {
        "region_id": "R001",
        "sheet_name": "Measurements",
        "source_range": "A1:G6",
        "header_rows": [1, 2],
        "data_start_row": 3,
        "column_mappings": {
            "A": {"normalized_name": "sample_label", "role": "sample", "data_type": "string", "unit_original": None},
            "B": {"normalized_name": "temperature", "role": "condition", "data_type": "number", "unit_original": "°C"},
            "C": {"normalized_name": "pH", "role": "condition", "data_type": "number", "unit_original": None},
            "D": {"normalized_name": "time", "role": "independent_variable", "data_type": "number", "unit_original": "h"},
            "E": {"normalized_name": "response", "role": "dependent_variable", "data_type": "number", "unit_original": "a.u."},
            "F": {"normalized_name": "replicate_label", "role": "replicate", "data_type": "string", "unit_original": None},
            "G": {"normalized_name": "acquisition_date", "role": "metadata", "data_type": "datetime", "unit_original": None},
        },
        "sample_column": "A",
        "condition_columns": ["B", "C"],
        "x_column": "D",
        "y_columns": ["E"],
        "grouping_columns": ["A", "B"],
        "replicate_column": "F",
        "replicate_kind": "unknown",
        "replicate_definition": None,
        "replicate_independence_confirmed": False,
        "time_column": "G",
        "cycle_column": None,
        "channel_column": None,
        "observation_type": "measured",
        "missing_value_policy": "preserve_as_missing",
        "formula_value_policy": formula_policy,
        "merged_cell_policy": "forward_fill_metadata" if body_fill else "preserve_blanks",
        "forward_fill_columns": ["A"] if body_fill else [],
        "numeric_limits": {"E": {"minimum": 1.1, "maximum": 2.0}},
    }
    return {
        "schema_version": "1.0.0",
        "mapping_status": "confirmed",
        "confirmation": {
            "confirmed_by": "synthetic-test-reviewer",
            "confirmed_at": "2026-01-01T00:00:00+00:00",
            "confirmation_method": "explicit_user_review",
            "notes": "Synthetic test fixture; no real research workbook.",
        },
        "ai_suggestion_state": "not_requested",
        "ai_suggestions": [],
        "source_workbook": record["original_name"],
        "source_sha256": record["sha256"],
        "source_artifact_ids": [record["artifact_id"]],
        "regions": [region],
    }


def _jsonl(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_inspect_reports_multiple_sheets_hidden_rows_merged_cells_tables_names_and_formulas(tmp_path: Path):
    source = _make_workbook(tmp_path / "inspection.xlsx")
    report = inspect_workbook(source)
    by_name = {item["sheet_name"]: item for item in report["sheets"]}
    assert by_name["Measurements"]["sheet_state"] == "visible"
    assert by_name["HiddenMeasurements"]["sheet_state"] == "hidden"
    assert "A1:A2" in by_name["Measurements"]["merged_cells"]
    assert 4 in by_name["Measurements"]["hidden_rows"]
    assert "G" in by_name["Measurements"]["hidden_columns"]
    assert by_name["Measurements"]["formula_count"] >= 1
    assert report["preflight"]["formulas_executed"] is False
    assert any(item["name"] == "SyntheticTable" for item in by_name["TableData"]["tables"])
    assert any(item["name"] == "MeasurementValues" for item in report["defined_names"])
    assert len(by_name["Measurements"]["data_region_candidates"]) >= 2


def test_single_region_inspection_stops_at_needs_mapping_without_selecting_header(tmp_path: Path):
    workbook = Workbook()
    ws = workbook.active
    ws.title = "SingleTable"
    ws.append(["Sample", "Response (a.u.)"])
    ws.append(["S1", 1.2])
    ws.append(["S2", 1.4])
    source = tmp_path / "single-region.xlsx"
    workbook.save(source)

    report = inspect_workbook(source)
    assert report["status"] == "NEEDS_MAPPING"
    assert report["stages"]["table_region_detection"]["candidate_region_count"] == 1
    assert report["stages"]["table_region_detection"]["does_not_select_a_region"] is True
    assert report["stages"]["scientific_semantic_mapping"]["status"] == "NEEDS_MAPPING"
    assert report["stages"]["scientific_analysis"]["status"] == "NOT_RUN"


def test_inspect_emits_draft_mapping_template_not_an_approved_mapping(tmp_path: Path):
    source = _make_workbook(tmp_path / "template.xlsx")
    output = tmp_path / "inspection"
    result = inspect_to_directory(source, output)
    template = json.loads((output / "mapping_template.json").read_text(encoding="utf-8"))
    assert result["status"] == "AMBIGUOUS_STRUCTURE"
    assert result["mapping_status"] == "draft_requires_researcher_confirmation"
    assert result["stage_statuses"]["scientific_semantic_mapping"]["status"] == "NEEDS_MAPPING"
    assert result["coverage"]["data_region_identification_coverage"]["ratio"] is None
    assert (output / "raw_cell_inventory.jsonl").is_file()
    assert template["mapping_status"] == "draft"
    assert template["regions"]
    assert all(item["region_review_required"] for item in template["regions"])
    assert all(item["column_mappings"] == {} for item in template["regions"])


def test_ai_preview_is_bounded_and_retains_source_coordinates_and_formula_cache_fields(tmp_path: Path):
    source = _make_workbook(
        tmp_path / "bounded-preview.xlsx",
        formula_in_measurement=True,
    )
    inspection_dir = tmp_path / "bounded-preview-inspection"
    inspect_to_directory(source, inspection_dir)
    inspection = json.loads(
        (inspection_dir / "workbook_inspection.json").read_text(encoding="utf-8")
    )
    mapping_template = json.loads(
        (inspection_dir / "mapping_template.json").read_text(encoding="utf-8")
    )
    region = inspection["sheets"][0]["data_region_candidates"][0]
    preview = region["data_preview"]
    assert preview["proposal_only"] is True
    assert len(preview["rows"]) <= 8
    assert all(len(row["cells"]) <= 12 for row in preview["rows"])
    preview_cells = {
        item["cell"]: item
        for row in preview["rows"]
        for item in row["cells"]
    }
    assert preview_cells["E6"]["raw_value"] == "=1+0.5"
    assert preview_cells["E6"]["formula"] == "=1+0.5"
    assert preview_cells["E6"]["cached_value_available"] is False
    assert "E6" in {
        item["cell"]
        for row in mapping_template["regions"][0]["data_preview"]["rows"]
        for item in row["cells"]
    }


def test_inspection_exports_raw_cells_outside_regions_formula_text_and_unit_text(tmp_path: Path):
    source = _make_workbook(tmp_path / "raw-inventory.xlsx")
    output = tmp_path / "inventory"
    report = inspect_to_directory(source, output)
    inventory = _jsonl(output / "raw_cell_inventory.jsonl")
    lookup = {(item["sheet_name"], item["cell"]): item for item in inventory}
    assert report["stage_statuses"]["workbook_reading"]["status"] == "COMPLETED"
    assert lookup[("Measurements", "B9")]["raw_value"] == "Separate region candidate"
    assert lookup[("Measurements", "E2")]["raw_value"] == "Response (a.u.)"
    assert lookup[("Measurements", "H3")]["formula"] == "=SUM(E3:E6)"
    assert lookup[("Measurements", "H3")]["raw_value"] == "=SUM(E3:E6)"
    assert lookup[("Measurements", "H3")]["cached_value_available"] is False
    assert report["coverage"]["workbook_structure_read_coverage"]["ratio"] == 1.0


def test_inspection_flags_charts_and_cell_comments_and_blocks_scientific_parse(tmp_path: Path):
    source = _make_workbook(tmp_path / "unsupported-components.xlsx")
    workbook = load_workbook(source)
    worksheet = workbook["Measurements"]
    chart = BarChart()
    chart.add_data(Reference(worksheet, min_col=5, min_row=1, max_row=6), titles_from_data=True)
    worksheet.add_chart(chart, "J1")
    worksheet["B9"].comment = Comment("Operator note not represented as cell data", "Synthetic")
    workbook.save(source)
    workbook.close()

    project, artifact_id, record = _register(tmp_path, source)
    inspection_dir = tmp_path / "unsupported-components-inspection"
    result = inspect_to_directory(source, inspection_dir)
    inspection = json.loads(
        (inspection_dir / "workbook_inspection.json").read_text(encoding="utf-8")
    )
    assert result["status"] == "UNSUPPORTED_FORMAT"
    assert "charts" in inspection["unsupported_features"]
    assert "drawings" in inspection["unsupported_features"]
    assert "comments_and_threaded_comments" in inspection["unsupported_features"]
    assert inspection["stages"]["table_region_detection"]["status"] == "BLOCKED_UNSUPPORTED_COMPONENTS"
    assert (inspection_dir / "raw_cell_inventory.jsonl").is_file()

    with pytest.raises(ValueError, match="unsupported workbook components"):
        parse_registered_workbook(
            project, artifact_id, _mapping(record),
            tmp_path / "derived" / "unsupported-components-parse",
        )


def test_inspect_marks_unsupported_legacy_xls_without_falling_back_to_text(tmp_path: Path):
    legacy = tmp_path / "legacy.xls"
    legacy.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    output = tmp_path / "legacy-inspection"
    result = inspect_to_directory(legacy, output)
    saved = json.loads((output / "workbook_inspection.json").read_text(encoding="utf-8"))
    assert result["status"] == "UNSUPPORTED_FORMAT"
    assert saved["stages"]["scientific_analysis"]["status"] == "NOT_RUN"


def test_inspect_reports_header_hierarchy_candidates_without_selecting_one(tmp_path: Path):
    source = _make_workbook(tmp_path / "hierarchy.xlsx")
    report = inspect_workbook(source)
    region = report["sheets"][0]["data_region_candidates"][0]
    assert region["header_hierarchy_candidates"]
    assert all(
        item["decision"] == "candidate_only_user_confirmation_required"
        for item in region["header_hierarchy_candidates"]
    )


def test_mapping_schema_accepts_draft_template_and_requires_complete_confirmed_regions(tmp_path: Path):
    source = _make_workbook(tmp_path / "schema-draft.xlsx")
    inspection_dir = tmp_path / "schema-inspection"
    inspect_to_directory(source, inspection_dir)
    template = json.loads((inspection_dir / "mapping_template.json").read_text(encoding="utf-8"))
    schema = json.loads(
        (Path(__file__).parents[1] / "schemas" / "excel_mapping.schema.json").read_text(encoding="utf-8")
    )
    validator = Draft202012Validator(schema)
    assert validator.is_valid(template)

    project, artifact_id, record = _register(tmp_path, source)
    confirmed = _mapping(record)
    assert validator.is_valid(confirmed)
    incomplete = _mapping(record)
    incomplete["regions"][0]["header_rows"] = []
    assert not validator.is_valid(incomplete)


def test_xlsm_non_macro_reading_uses_same_inspection_without_saving_or_executing(tmp_path: Path):
    xlsx = _make_workbook(tmp_path / "same.xlsx")
    xlsm = tmp_path / "same.xlsm"
    xlsm.write_bytes(xlsx.read_bytes())
    original_hash = __import__("hashlib").sha256(xlsm.read_bytes()).hexdigest()
    report = inspect_workbook(xlsm)
    assert report["format_id"] == "excel_workbook"
    assert report["preflight"]["macros_executed"] is False
    assert __import__("hashlib").sha256(xlsm.read_bytes()).hexdigest() == original_hash


def test_inspection_and_registration_refuse_symlink_sources(tmp_path: Path):
    source = _make_workbook(tmp_path / "real.xlsx")
    link = tmp_path / "linked.xlsx"
    try:
        link.symlink_to(source)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is unavailable on this platform")
    with pytest.raises(ValueError, match="symbolic-link"):
        inspect_workbook(link)
    with pytest.raises(ValueError, match="symlink"):
        register_inputs(tmp_path / "project", link)


def test_derived_output_refuses_symlinked_directory(tmp_path: Path):
    source = _make_workbook(tmp_path / "output-link.xlsx")
    target = tmp_path / "real-derived"
    target.mkdir()
    link = tmp_path / "linked-derived"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is unavailable on this platform")
    with pytest.raises(ValueError, match="symbolic link"):
        inspect_to_directory(source, link / "inspect")


def test_preflight_rejects_a_sparse_workbook_with_an_excessive_scan_rectangle(tmp_path: Path):
    workbook = Workbook()
    ws = workbook.active
    ws["A1"] = "small table"
    ws["SR5000"] = 1
    source = tmp_path / "sparse-large-grid.xlsx"
    workbook.save(source)
    with pytest.raises(ValueError, match="bounded worksheet grid-scan limit"):
        inspect_workbook(source)


def test_preflight_rejects_corrupt_or_non_ooxml_files(tmp_path: Path):
    corrupt = tmp_path / "bad.xlsx"
    corrupt.write_bytes(b"not an OOXML workbook")
    with pytest.raises(ValueError, match="ZIP/OOXML"):
        inspect_workbook(corrupt)
    legacy = tmp_path / "legacy.xls"
    legacy.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    with pytest.raises(ValueError, match="only .xlsx"):
        inspect_workbook(legacy)


def test_parse_rejects_unconfirmed_mapping_before_output_creation(tmp_path: Path):
    source = _make_workbook(tmp_path / "unconfirmed.xlsx")
    project, artifact_id, record = _register(tmp_path, source)
    mapping = _mapping(record)
    mapping["mapping_status"] = "draft"
    output = tmp_path / "derived"
    with pytest.raises(ValueError, match="draft/proposed"):
        parse_registered_workbook(project, artifact_id, mapping, output)
    assert not output.exists()


def test_confirmed_mapping_is_copied_and_ai_suggestions_remain_unconfirmed(tmp_path: Path):
    source = _make_workbook(tmp_path / "mapping-audit.xlsx")
    project, artifact_id, record = _register(tmp_path, source)
    mapping = _mapping(record)
    mapping["ai_suggestion_state"] = "available"
    mapping["ai_suggestions"] = [{
        "origin": "ai",
        "status": "unconfirmed",
        "proposal": {"region_id": "R999", "sheet_name": "Other"},
        "source_evidence": [{"sheet": "Measurements", "cell": "A1"}],
        "confidence": 0.51,
        "model_id": "synthetic-test-model",
    }]
    output = tmp_path / "derived" / "mapping-audit"
    parse_registered_workbook(project, artifact_id, mapping, output)
    persisted = json.loads((output / "mapping_config.json").read_text(encoding="utf-8"))
    dataset = json.loads((output / "regions" / "R001" / "dataset.json").read_text(encoding="utf-8"))
    assert persisted["ai_suggestions"][0]["status"] == "unconfirmed"
    assert dataset["mapping_confirmation"]["confirmation_method"] == "explicit_user_review"
    assert dataset["mapping_config_sha256"]


def test_mapping_requires_explicit_metadata_axis_and_unit_decisions(tmp_path: Path):
    source = _make_workbook(tmp_path / "explicit-metadata.xlsx")
    project, artifact_id, record = _register(tmp_path, source)

    missing_axis_decision = _mapping(record)
    del missing_axis_decision["regions"][0]["sample_column"]
    with pytest.raises(ValueError, match="missing required fields"):
        parse_registered_workbook(
            project, artifact_id, missing_axis_decision,
            tmp_path / "derived" / "missing-axis-decision",
        )

    missing_unit_decision = _mapping(record)
    del missing_unit_decision["regions"][0]["column_mappings"]["E"]["unit_original"]
    with pytest.raises(ValueError, match="must explicitly declare unit_original"):
        parse_registered_workbook(
            project, artifact_id, missing_unit_decision,
            tmp_path / "derived" / "missing-unit-decision",
        )


def test_parse_requires_confirmation_record_not_only_mapping_status(tmp_path: Path):
    source = _make_workbook(tmp_path / "confirmation-required.xlsx")
    project, artifact_id, record = _register(tmp_path, source)
    mapping = _mapping(record)
    mapping["confirmation"] = None
    with pytest.raises(ValueError, match="requires confirmation"):
        parse_registered_workbook(project, artifact_id, mapping, tmp_path / "derived" / "no-confirmation")


def test_parse_multirow_headers_and_merged_headers_preserve_source_labels_and_cells(tmp_path: Path):
    source = _make_workbook(tmp_path / "mapped.xlsx")
    before_hash = __import__("hashlib").sha256(source.read_bytes()).hexdigest()
    project, artifact_id, record = _register(tmp_path, source)
    output = tmp_path / "derived" / "parsed"
    result = parse_registered_workbook(project, artifact_id, _mapping(record), output)
    region = output / "regions" / "R001"
    dataset = json.loads((region / "dataset.json").read_text(encoding="utf-8"))
    observations = _jsonl(region / "observations.jsonl")
    provenance = _jsonl(region / "cell_provenance.jsonl")
    by_column = {item["name"]: item for item in dataset["columns"]}
    assert result["status"] == "PARSED_WITH_WARNINGS"
    assert dataset["artifact_ids"] == [artifact_id]
    assert dataset["source_sha256"] == record["sha256"]
    assert by_column["temperature"]["source_header_path"] == ["Condition", "Temperature (°C)"]
    assert by_column["response"]["source_label"] == "Response (a.u.)"
    assert dataset["source_locators"][0]["sheet_name"] == "Measurements"
    assert len(observations) == 4
    assert all(item["source_artifact_ids"] == [artifact_id] for item in observations)
    assert any(item["cell"] == "E5" and item["raw_value"] == "bad" for item in provenance)
    assert (region / "normalized_table.csv").is_file()
    assert (region / "parse_report.json").is_file()
    assert (region / "qc_report.json").is_file()
    assert __import__("hashlib").sha256(source.read_bytes()).hexdigest() == before_hash
    assert resolve_artifact_path(project, artifact_id).is_file()


def test_parse_records_missing_invalid_values_and_qc_without_modifying_them(tmp_path: Path):
    source = _make_workbook(tmp_path / "qc.xlsx")
    project, artifact_id, record = _register(tmp_path, source)
    output = tmp_path / "derived" / "qc"
    parse_registered_workbook(project, artifact_id, _mapping(record), output)
    region = output / "regions" / "R001"
    qc = json.loads((region / "qc_report.json").read_text(encoding="utf-8"))
    dataset = json.loads((region / "dataset.json").read_text(encoding="utf-8"))
    observations = _jsonl(region / "observations.jsonl")
    response_values = [item for item in observations if item["variable"] == "response"]
    assert qc["missing_counts_by_column"]["response"] == 1
    assert qc["invalid_counts_by_column"]["response"] == 1
    assert qc["numeric_summary_by_column"]["response"]["below_minimum"] == 1
    assert qc["status"] == "completed"
    assert dataset["columns"][4]["non_empty"] == 3
    assert any(item["value_status"] == "missing" for item in response_values)
    assert any(item["value_status"] == "parse_failed" for item in response_values)


def test_formula_policy_excludes_uncomputed_cells_and_preserves_formula_text(tmp_path: Path):
    source = _make_workbook(tmp_path / "formula.xlsx", formula_in_measurement=True)
    project, artifact_id, record = _register(tmp_path, source)
    mapping = _mapping(record, formula_policy="cached_only")
    output = tmp_path / "derived" / "formula"
    parse_registered_workbook(project, artifact_id, mapping, output)
    region = output / "regions" / "R001"
    qc = json.loads((region / "qc_report.json").read_text(encoding="utf-8"))
    observations = _jsonl(region / "observations.jsonl")
    formula_observation = next(item for item in observations if item["source_locator"]["cell"] == "E6")
    provenance = next(item for item in _jsonl(region / "cell_provenance.jsonl") if item["cell"] == "E6")
    assert formula_observation["value_status"] == "parse_failed"
    assert "formula_not_executed" in formula_observation["quality_flags"]
    assert provenance["formula"] == "=1+0.5"
    assert provenance["cached_value"] is None
    assert qc["formula_missing_cached_value_count"] == 1


def test_formula_cache_is_preserved_separately_from_unexecuted_expression(tmp_path: Path):
    source = _make_workbook(
        tmp_path / "formula-cache.xlsx",
        formula_in_measurement=True,
    )
    _inject_formula_cache(source, "E6", "1.5")
    project, artifact_id, record = _register(tmp_path, source)
    output = tmp_path / "derived" / "cached-formula"
    parse_registered_workbook(
        project, artifact_id, _mapping(record, formula_policy="cached_only"), output
    )
    region = output / "regions" / "R001"
    observation = next(
        item for item in _jsonl(region / "observations.jsonl")
        if item["source_locator"]["cell"] == "E6"
    )
    provenance = next(
        item for item in _jsonl(region / "cell_provenance.jsonl")
        if item["cell"] == "E6"
    )
    assert observation["value_status"] == "observed"
    assert observation["value"] == 1.5
    assert "formula_not_executed" in observation["quality_flags"]
    assert "cached_formula_value_not_recalculated_or_independently_verified" in observation["quality_flags"]
    assert provenance["formula"] == "=1+0.5"
    assert provenance["cached_value"] == 1.5
    assert provenance["cached_value_available"] is True
    assert provenance["raw_value"] == "=1+0.5"


def test_formula_policy_reject_fails_before_derived_output_is_created(tmp_path: Path):
    source = _make_workbook(tmp_path / "formula-reject.xlsx", formula_in_measurement=True)
    project, artifact_id, record = _register(tmp_path, source)
    output = tmp_path / "derived" / "reject"
    with pytest.raises(ValueError, match="formula found"):
        parse_registered_workbook(project, artifact_id, _mapping(record, formula_policy="reject"), output)
    assert not output.exists()


def test_forward_fill_is_applied_only_to_confirmed_metadata_columns(tmp_path: Path):
    source = _make_workbook(tmp_path / "merged-body.xlsx", body_merge=True)
    project, artifact_id, record = _register(tmp_path, source)
    no_fill = _mapping(record)
    output_a = tmp_path / "derived" / "no-fill"
    parse_registered_workbook(project, artifact_id, no_fill, output_a)
    observations_a = _jsonl(output_a / "regions" / "R001" / "observations.jsonl")
    row4_a = next(item for item in observations_a if item["source_locator"]["cell"] == "E4")
    assert row4_a["metadata"]["sample_label_raw"] is None

    with_fill = _mapping(record, body_fill=True)
    output_b = tmp_path / "derived" / "with-fill"
    parse_registered_workbook(project, artifact_id, with_fill, output_b)
    observations_b = _jsonl(output_b / "regions" / "R001" / "observations.jsonl")
    row4_b = next(item for item in observations_b if item["source_locator"]["cell"] == "E4")
    assert row4_b["metadata"]["sample_label_raw"] == "S1"
    assert "metadata_value_forward_filled_from_merged_or_blank_cell" not in row4_a["quality_flags"]
    assert "metadata_value_forward_filled_from_merged_or_blank_cell" in row4_b["quality_flags"]


def test_mapping_rejects_unknown_sheet_out_of_range_columns_and_unconfirmed_units(tmp_path: Path):
    source = _make_workbook(tmp_path / "bad-mapping.xlsx")
    project, artifact_id, record = _register(tmp_path, source)
    bad_sheet = _mapping(record)
    bad_sheet["regions"][0]["sheet_name"] = "not a sheet"
    with pytest.raises(ValueError, match="unknown worksheet"):
        parse_registered_workbook(project, artifact_id, bad_sheet, tmp_path / "derived" / "bad-sheet")

    bad_column = _mapping(record)
    bad_column["regions"][0]["column_mappings"]["Z"] = {
        "normalized_name": "not_in_range", "role": "metadata", "data_type": "string"
    }
    with pytest.raises(ValueError, match="outside source_range"):
        parse_registered_workbook(project, artifact_id, bad_column, tmp_path / "derived" / "bad-column")

    bad_unit = _mapping(record)
    bad_unit["regions"][0]["column_mappings"]["E"]["unit_normalized"] = "mA"
    with pytest.raises(ValueError, match="unit conversion is not implemented"):
        parse_registered_workbook(project, artifact_id, bad_unit, tmp_path / "derived" / "bad-unit")


def test_register_parse_analyze_and_evidence_package_form_a_traceable_analysis_loop(tmp_path: Path):
    source = _make_workbook(tmp_path / "end-to-end.xlsx")
    project, artifact_id, record = _register(tmp_path, source)
    parse_dir = tmp_path / "derived" / "parse"
    parse_registered_workbook(project, artifact_id, _mapping(record), parse_dir)
    dataset_json = parse_dir / "regions" / "R001" / "dataset.json"
    analysis_dir = tmp_path / "derived" / "analysis"
    report = analyze_parsed_region(parse_dir, analysis_dir, region_id="R001")
    assert report["operation_id"] == "statistics.descriptive"
    assert report["source_artifact_ids"] == [artifact_id]
    assert report["upstream_source_sha256"] == record["sha256"]
    assert report["input_row_count"] == 4
    assert report["group_count"] == 2
    assert report["source_hashes"] == sorted({record["sha256"], report["normalized_input_sha256"]})

    package = build_evidence_package(
        [dataset_json], statistics_reports=[analysis_dir / "statistics_summary.json"]
    )
    schema_path = Path(__file__).parents[1] / "schemas" / "evidence_package.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(package)
    assert package["dataset_count"] == 1
    assert package["statistics_report_count"] == 1
    assert package["datasets"][0]["source_artifact_ids"] == [artifact_id]
    assert package["statistics_reports"][0]["source_artifact_ids"] == [artifact_id]
    assert "raw rows" in package["omission_policy"]


def test_one_command_workflow_completes_parse_analysis_qc_and_evidence_package(tmp_path: Path):
    source = _make_workbook(tmp_path / "one-command.xlsx")
    project, artifact_id, record = _register(tmp_path, source)
    output = tmp_path / "derived" / "workflow"
    result = run_scientific_workflow(project, artifact_id, _mapping(record), output)
    # The standard fixture contains an invalid numeric cell ("bad"), so the
    # workflow must now report a truthful partial status instead of COMPLETED.
    assert result["status"] == "PARTIAL"
    assert result["region_statuses"][0]["parse_status"] == "partial"
    assert result["stages"]["scientific_semantic_mapping"]["status"] == "CONFIRMED"
    assert result["stages"]["scientific_analysis"]["status"] == "PARTIAL"
    assert result["stages"]["quality_control"]["status"] == "COMPLETED_WITH_WARNINGS"
    assert result["stages"]["evidence_package"]["status"] == "COMPLETED"
    assert (output / "parse" / "mapping_config.json").is_file()
    parse_manifest = json.loads(
        (output / "parse" / "dataset_manifest.json").read_text(encoding="utf-8")
    )
    workflow_report = json.loads(
        (output / "workflow_report.json").read_text(encoding="utf-8")
    )
    assert parse_manifest["output_dir"] == str((output / "parse").resolve())
    assert workflow_report["output_dir"] == str(output.resolve())
    assert (output / "parse" / "regions" / "R001" / "observations.jsonl").is_file()
    assert (output / "parse" / "regions" / "R001" / "qc_report.json").is_file()
    assert (output / "analysis" / "R001" / "statistics_summary.json").is_file()
    assert (output / "evidence_package.json").is_file()


def test_workflow_failure_does_not_commit_parse_registry_event(tmp_path: Path):
    source = _make_workbook(tmp_path / "workflow-analysis-failure.xlsx")
    project, artifact_id, record = _register(tmp_path, source)
    mapping = _mapping(record)
    mapping["regions"][0]["column_mappings"]["E"]["data_type"] = "string"
    output = tmp_path / "derived" / "workflow-failure"

    with pytest.raises(ValueError, match="not explicitly mapped as numeric"):
        run_scientific_workflow(project, artifact_id, mapping, output)

    assert not output.exists()
    stored = json.loads(
        (project / "registry" / "artifacts" / f"{artifact_id}.json").read_text(encoding="utf-8")
    )
    assert stored.get("parse_status") == record.get("parse_status")
    events_path = project / "registry" / "events" / "events.jsonl"
    events = _jsonl(events_path)
    assert not any(
        event.get("event_type") == "artifact_parsed"
        and event.get("artifact_id") == artifact_id
        for event in events
    )


def test_independent_replicate_summary_requires_explicit_mapping_declaration(tmp_path: Path):
    source = _make_workbook(tmp_path / "replicates.xlsx")
    project, artifact_id, record = _register(tmp_path, source)
    mapping = _mapping(record)
    region = mapping["regions"][0]
    region["grouping_columns"] = ["B"]
    region["replicate_kind"] = "independent"
    region["replicate_definition"] = "Each replicate label represents a separately prepared experimental unit."
    region["replicate_independence_confirmed"] = True
    parse_dir = tmp_path / "derived" / "replicates"
    parse_registered_workbook(project, artifact_id, mapping, parse_dir)
    report = analyze_parsed_region(parse_dir, tmp_path / "derived" / "replicate-analysis")
    assert report["configuration"]["replicate_kind"] == "independent"
    assert report["groups"][0]["variables"][0]["independent_replicate_summary"] is not None


def test_parse_rejects_independent_replicates_without_confirmation(tmp_path: Path):
    source = _make_workbook(tmp_path / "replicate-warning.xlsx")
    project, artifact_id, record = _register(tmp_path, source)
    mapping = _mapping(record)
    mapping["regions"][0]["replicate_kind"] = "independent"
    mapping["regions"][0]["replicate_independence_confirmed"] = False
    with pytest.raises(ValueError, match="replicate_independence_confirmed"):
        parse_registered_workbook(project, artifact_id, mapping, tmp_path / "derived" / "reject-independent")


def test_parser_refuses_raw_directory_output_and_existing_output(tmp_path: Path):
    source = _make_workbook(tmp_path / "output-guards.xlsx")
    project, artifact_id, record = _register(tmp_path, source)
    with pytest.raises(ValueError, match="raw/original_received"):
        parse_registered_workbook(
            project, artifact_id, _mapping(record), project / "data" / "original_received" / "unsafe"
        )
    existing = tmp_path / "already-there"
    existing.mkdir()
    with pytest.raises(FileExistsError):
        parse_registered_workbook(project, artifact_id, _mapping(record), existing)


def test_two_workbooks_can_be_registered_and_parsed_without_shared_state(tmp_path: Path):
    source_a = _make_workbook(tmp_path / "first.xlsx")
    source_b = _make_workbook(tmp_path / "second.xlsx")
    # Make the second workbook genuinely different so deterministic dataset IDs
    # derived from the source hash must differ.
    from openpyxl import load_workbook as _load_workbook

    workbook_b = _load_workbook(source_b)
    workbook_b["Measurements"]["B9"] = "Different second workbook"
    workbook_b.save(source_b)
    project_a, artifact_a, record_a = _register(tmp_path / "a", source_a)
    project_b, artifact_b, record_b = _register(tmp_path / "b", source_b)
    out_a = tmp_path / "derived" / "first"
    out_b = tmp_path / "derived" / "second"
    parse_registered_workbook(project_a, artifact_a, _mapping(record_a), out_a)
    parse_registered_workbook(project_b, artifact_b, _mapping(record_b), out_b)
    dataset_a = json.loads((out_a / "regions" / "R001" / "dataset.json").read_text(encoding="utf-8"))
    dataset_b = json.loads((out_b / "regions" / "R001" / "dataset.json").read_text(encoding="utf-8"))
    assert dataset_a["source_sha256"] == record_a["sha256"]
    assert dataset_b["source_sha256"] == record_b["sha256"]
    assert dataset_a["dataset_id"] != dataset_b["dataset_id"]


SENTINEL = "LEAK_SENTINEL_7f3a9c"


def test_evidence_export_strips_nested_preview_sentinels(tmp_path: Path):
    """Preview content in a draft-style mapping must not reach a formal package."""
    source = _make_workbook(tmp_path / "preview-leak.xlsx")
    project, artifact_id, record = _register(tmp_path, source)
    mapping = _mapping(record)
    region = mapping["regions"][0]
    region["data_preview"] = {"rows": [{"cell": "X1", "raw_value": SENTINEL}]}
    region["header_candidates"] = [{"row": 1, "note": SENTINEL}]
    region["header_hierarchy_candidates"] = [{"columns": [{"note": SENTINEL}]}]
    region["region_mapping_nested_preview"] = {"deep": [{"data_preview": {"rows": [SENTINEL]}}]}
    output = tmp_path / "derived" / "preview-leak"
    run_scientific_workflow(project, artifact_id, mapping, output)
    dataset = json.loads(
        (output / "parse" / "regions" / "R001" / "dataset.json").read_text(encoding="utf-8")
    )
    package = json.loads((output / "evidence_package.json").read_text(encoding="utf-8"))
    assert SENTINEL not in json.dumps(dataset, ensure_ascii=False)
    assert SENTINEL not in json.dumps(package, ensure_ascii=False)
    assert "data_preview" not in json.dumps(package, ensure_ascii=False)
    assert "header_candidates" not in json.dumps(package, ensure_ascii=False)


def test_workflow_reports_partial_when_formula_cache_is_missing(tmp_path: Path):
    source = _make_workbook(tmp_path / "no-cache.xlsx", formula_in_measurement=True)
    project, artifact_id, record = _register(tmp_path, source)
    output = tmp_path / "derived" / "no-cache"
    report = run_scientific_workflow(
        project, artifact_id, _mapping(record, formula_policy="cached_only"), output
    )
    assert report["status"] != "COMPLETED"
    assert report["region_statuses"][0]["parse_status"] == "partial"
    assert report["totals"]["formula_missing_cached_value_count"] >= 1
    assert report["stages"]["scientific_analysis"]["status"] != "COMPLETED"


def test_workflow_reports_partial_when_values_are_invalid(tmp_path: Path):
    source = _make_workbook(tmp_path / "invalid-values.xlsx")
    project, artifact_id, record = _register(tmp_path, source)
    output = tmp_path / "derived" / "invalid-values"
    report = run_scientific_workflow(project, artifact_id, _mapping(record), output)
    assert report["status"] == "PARTIAL"
    assert report["region_statuses"][0]["parse_status"] == "partial"
    assert report["totals"]["unparsed_record_count"] >= 1
    stored = json.loads(
        (project / "registry" / "artifacts" / f"{artifact_id}.json").read_text(encoding="utf-8")
    )
    assert stored["parse_status"] == "partial"
