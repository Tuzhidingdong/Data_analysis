from __future__ import annotations

import csv
import json
import re
import shutil
from pathlib import Path

import pytest

from data_analysis.core.batch import run_batch_document
from data_analysis.core.batch_manifest import build_batch_document, build_batch_file


def _copy_demo(tmp_path: Path) -> Path:
    source = Path(__file__).resolve().parents[1] / "examples" / "synthetic_demo_project"
    target = tmp_path / "demo"
    shutil.copytree(source, target)
    return target


def test_manifest_builder_uses_explicit_rows_and_runs_batch(tmp_path: Path):
    project = _copy_demo(tmp_path)
    document = build_batch_document(
        project,
        "workflows/demo_batch.json",
        batch_id="manifest-built-demo",
    )

    assert [sample["sample_id"] for sample in document["samples"]] == [
        "DEMO-01", "DEMO-02", "DEMO-03"
    ]
    assert document["samples"][0]["variables"]["source_file"] == (
        "data/original_received/DEMO-01.csv"
    )
    assert document["samples"][0]["variables"]["condition_id"] == "synthetic-series"
    assert document["samples"][0]["variables"]["replicate_id"] == "replicates-in-file"
    assert document["generation"]["sample_identity_policy"] == "explicit_sample_manifest_only"

    result = run_batch_document(project, document, "manifest-built-demo")
    assert result["status"] == "succeeded"
    assert result["counts"]["succeeded"] == 3
    assert result["attention_sample_ids"] == ["DEMO-02"]
    assert result["total_issue_count"] == 1


def test_manifest_builder_supports_explicit_defaults_but_manifest_wins(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,source_file,value_column,group_column\n"
        "A,data/original_received/DEMO-01.csv,measured_capacity,condition\n"
        "B,data/original_received/DEMO-02.csv,,condition\n",
        encoding="utf-8",
    )
    document = build_batch_document(
        project,
        "workflows/demo_batch.json",
        batch_id="defaults-demo",
        defaults={"value_column": "capacity_mAh", "group_column": "shared_group"},
    )
    first, second = document["samples"]
    assert first["variables"]["value_column"] == "measured_capacity"
    assert second["variables"]["value_column"] == "capacity_mAh"
    assert first["variables"]["group_column"] == "condition"
    assert second["variables"]["group_column"] == "condition"


def test_manifest_builder_rejects_missing_workflow_variables(tmp_path: Path):
    project = _copy_demo(tmp_path)
    source = project / "workflows/missing_variable.json"
    document = json.loads((project / "workflows/demo_batch.json").read_text(encoding="utf-8"))
    document["workflow"]["tasks"][0]["config"]["source"] = "${sample.unlisted_column}"
    source.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="no batch variable 'unlisted_column'"):
        build_batch_document(project, source, batch_id="missing-variable")


def test_manifest_builder_rejects_duplicate_ids_and_unsafe_paths(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,source_file\n"
        "A,data/original_received/DEMO-01.csv\n"
        "A,data/original_received/DEMO-02.csv\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate sample_id"):
        build_batch_document(project, "workflows/demo_batch.json", batch_id="duplicate")

    manifest.write_text(
        "sample_id,source_file\n"
        "A,../outside.csv\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="must remain inside project root"):
        build_batch_document(project, "workflows/demo_batch.json", batch_id="unsafe-path")


def test_manifest_builder_rejects_duplicate_headers_and_empty_manifest(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text("sample_id,source_file,source_file\nA,x,y\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate column names"):
        build_batch_document(project, "workflows/demo_batch.json", batch_id="duplicate-header")

    manifest.write_text("sample_id,source_file\n\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no populated sample rows"):
        build_batch_document(project, "workflows/demo_batch.json", batch_id="empty")


def test_manifest_builder_writes_output_without_overwriting(tmp_path: Path):
    project = _copy_demo(tmp_path)
    result = build_batch_file(
        project,
        "workflows/demo_batch.json",
        "workflows/from_manifest.json",
        batch_id="written-demo",
    )
    assert result["sample_count"] == 3
    output = project / "workflows/from_manifest.json"
    assert json.loads(output.read_text(encoding="utf-8"))["batch_id"] == "written-demo"
    with pytest.raises(FileExistsError, match="already exists"):
        build_batch_file(
            project,
            "workflows/demo_batch.json",
            "workflows/from_manifest.json",
            batch_id="written-demo-2",
        )



def test_manifest_builder_applies_explicit_scalar_casts(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,source_file,threshold,enabled\n"
        "A,data/original_received/DEMO-01.csv,0.125,true\n"
        "B,data/original_received/DEMO-02.csv,2,false\n",
        encoding="utf-8",
    )
    document = build_batch_document(
        project,
        "workflows/demo_batch.json",
        batch_id="typed-demo",
        casts={"threshold": "float", "enabled": "bool"},
    )
    first, second = document["samples"]
    assert first["variables"]["threshold"] == 0.125
    assert isinstance(first["variables"]["threshold"], float)
    assert first["variables"]["enabled"] is True
    assert second["variables"]["enabled"] is False

    manifest.write_text(
        "sample_id,source_file,threshold,enabled\n"
        "A,data/original_received/DEMO-01.csv,not-a-number,true\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="cannot be cast to float"):
        build_batch_document(
            project,
            "workflows/demo_batch.json",
            batch_id="invalid-cast",
            casts={"threshold": "float"},
        )


def test_manifest_builder_never_overwrites_source_inputs(tmp_path: Path):
    project = _copy_demo(tmp_path)
    with pytest.raises(ValueError, match="must not overwrite"):
        build_batch_file(
            project,
            "workflows/demo_batch.json",
            "metadata/sample_manifest.csv",
            batch_id="blocked-overwrite",
            overwrite=True,
        )
    with pytest.raises(ValueError, match="must not overwrite"):
        build_batch_file(
            project,
            "workflows/demo_batch.json",
            "workflows/demo_batch.json",
            batch_id="blocked-overwrite",
            overwrite=True,
        )



def test_manifest_sample_identity_is_never_derived_from_source_filename(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,source_file,condition_id,replicate_id\n"
        "researcher-label-A,data/original_received/DEMO-03.csv,cycled,R7\n",
        encoding="utf-8",
    )
    document = build_batch_document(
        project, "workflows/demo_batch.json", batch_id="explicit-identity"
    )
    sample = document["samples"][0]
    assert sample["sample_id"] == "researcher-label-A"
    assert sample["variables"]["source_file"] == "data/original_received/DEMO-03.csv"
    assert sample["variables"]["condition_id"] == "cycled"
    assert sample["variables"]["replicate_id"] == "R7"


def test_manifest_builder_checks_declared_custom_path_columns(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,xrd_source\n"
        "A,data/original_received/DEMO-01.csv\n",
        encoding="utf-8",
    )
    document = build_batch_document(
        project,
        "workflows/demo_batch.json",
        batch_id="custom-path",
        path_columns=("xrd_source",),
    )
    assert document["samples"][0]["variables"]["xrd_source"].endswith("DEMO-01.csv")

    manifest.write_text(
        "sample_id,xrd_source\n"
        "A,../external.xy\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="must remain inside project root"):
        build_batch_document(
            project,
            "workflows/demo_batch.json",
            batch_id="custom-path-escape",
            path_columns=("xrd_source",),
        )


def test_multimodal_manifest_template_covers_every_workflow_variable():
    root = Path(__file__).resolve().parents[1]
    workflow = json.loads(
        (root / "examples/batches/multimodal_sample_batch.json").read_text(encoding="utf-8")
    )
    manifest_path = root / "examples/batches/multimodal_sample_manifest_template.csv"
    with manifest_path.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        headers = set(reader.fieldnames or [])
        rows = list(reader)

    serialized = json.dumps(workflow["workflow"], ensure_ascii=False)
    variables = set(re.findall(r"\$\{sample\.([A-Za-z_][A-Za-z0-9_]*)\}", serialized))
    assert variables <= headers
    assert len(rows) == 1
    assert rows[0]["sample_id"] == "REPLACE_WITH_SAMPLE_ID"
    assert rows[0]["measurement_table"].endswith("REPLACE_WITH_MEASUREMENTS.csv")


def test_batch_manifest_temporary_path_cannot_overwrite_workflow(tmp_path: Path):
    project = _copy_demo(tmp_path)
    source_workflow = project / "workflows/batch_source.json.tmp"
    source_workflow.write_text(
        (project / "workflows/demo_batch.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    manifest = project / "metadata/sample_manifest.csv"
    with pytest.raises(ValueError, match="temporary file must not overwrite"):
        build_batch_file(
            project,
            "workflows/batch_source.json.tmp",
            "workflows/batch_source.json",
            batch_id="temporary-collision",
        )
    assert source_workflow.is_file()


def test_multimodal_manifest_template_builds_a_valid_batch(tmp_path: Path):
    root = Path(__file__).resolve().parents[1]
    project = tmp_path / "multimodal-project"
    (project / "metadata").mkdir(parents=True)
    (project / "workflows").mkdir()
    (project / "data/original_received").mkdir(parents=True)
    workflow_source = root / "examples/batches/multimodal_sample_batch.json"
    workflow_target = project / "workflows/multimodal.json"
    shutil.copyfile(workflow_source, workflow_target)

    template_path = root / "examples/batches/multimodal_sample_manifest_template.csv"
    with template_path.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        row = next(reader)
        headers = reader.fieldnames
    assert headers is not None

    replacements = {
        "sample_id": "MM-001",
        "sample_name": "Multimodal synthetic sample",
        "condition_id": "baseline",
        "replicate_id": "R1",
        "xrd_file": "data/original_received/MM-001.xrdml",
        "xrd_min_prominence": "12.5",
        "xdi_file": "data/original_received/MM-001.xdi",
        "eis_file": "data/original_received/MM-001-eis.csv",
        "battery_steps_file": "data/original_received/MM-001-battery.csv",
        "measurement_table": "data/original_received/MM-001-measurements.csv",
    }
    row.update(replacements)
    for key, value in row.items():
        if isinstance(value, str) and value.startswith("REPLACE_WITH_"):
            raise AssertionError(f"template placeholder was not replaced: {key}")
    for key in ("xrd_file", "xdi_file", "eis_file", "battery_steps_file", "measurement_table"):
        source = project / row[key]
        source.write_text("synthetic placeholder input\n", encoding="utf-8")

    manifest = project / "metadata/multimodal_manifest.csv"
    with manifest.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=headers, lineterminator="\n")
        writer.writeheader()
        writer.writerow(row)

    document = build_batch_document(
        project,
        workflow_target,
        batch_id="multimodal-test",
        manifest_csv=manifest,
        path_columns=("measurement_table",),
        casts={"xrd_min_prominence": "float"},
    )
    sample = document["samples"][0]
    assert sample["sample_id"] == "MM-001"
    assert sample["variables"]["xrd_min_prominence"] == 12.5
    assert isinstance(sample["variables"]["xrd_min_prominence"], float)
    assert sample["variables"]["measurement_table"] == (
        "data/original_received/MM-001-measurements.csv"
    )
    assert len(document["workflow"]["tasks"]) == 10
