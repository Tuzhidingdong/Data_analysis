from __future__ import annotations

import json
import math
from pathlib import Path

from data_analysis.core.workflow_cli import run_workflow_spec


def _write_spec(path: Path, tasks: list[dict], workflow_id: str) -> None:
    path.write_text(
        json.dumps({"schema_version": "1.0.0", "workflow_id": workflow_id, "tasks": tasks}),
        encoding="utf-8",
    )


def _task(task_id: str, handler_id: str, config: dict, depends_on: list[str] | None = None) -> dict:
    item = {"task_id": task_id, "handler_id": handler_id, "config": config}
    if depends_on:
        item["depends_on"] = depends_on
    return item


def test_eis_parse_then_metrics_uses_verified_dependency_output(tmp_path: Path):
    project = tmp_path / "project"
    source = project / "data" / "original_received" / "eis.csv"
    source.parent.mkdir(parents=True)
    source.write_text(
        "Freq/Hz,Re(Z)/Ohm,Im(Z)/Ohm\n"
        "1000,5,-1\n100,8,-5\n10,12,-2\n1,14,-0.2\n",
        encoding="utf-8",
    )
    spec = tmp_path / "workflow.json"
    _write_spec(
        spec,
        [
            _task("parse-eis", "adapter.parse", {
                "adapter_id": "stdlib.eis-table",
                "source": "data/original_received/eis.csv",
            }),
            _task("metrics", "analysis.run", {
                "operation_id": "eis.screening_metrics",
                "source_from": {"task_id": "parse-eis", "relative_path": "eis_spectrum.csv"},
            }, ["parse-eis"]),
        ],
        "eis-parse-metrics",
    )
    result = run_workflow_spec(project, spec, "eis-chain-01")
    assert result["summary"]["status"] == "succeeded"
    assert result["tasks"]["metrics"]["result"]["operation_id"] == "eis.screening_metrics"
    assert result["tasks"]["metrics"]["result"]["point_count"] == 4
    assert result["tasks"]["metrics"]["task"]["handler_id"] == "analysis.run"
    assert result["tasks"]["metrics"]["task"]["config"]["operation_id"] == "eis.screening_metrics"
    parse_output = next(
        item for item in result["tasks"]["parse-eis"]["outputs"]
        if item["path"].endswith("/eis_spectrum.csv")
    )
    assert result["tasks"]["metrics"]["result"]["source_sha256"] == parse_output["sha256"]
    assert any(item["path"].endswith("eis_metrics.json") for item in result["tasks"]["metrics"]["outputs"])


def test_xrd_parse_then_peak_analysis_uses_selected_scan(tmp_path: Path):
    project = tmp_path / "project"
    source = project / "data" / "original_received" / "xrd.xy"
    source.parent.mkdir(parents=True)
    rows = ["two_theta,intensity"]
    for index in range(201):
        x = 10 + index * 0.05
        y = 2 + 100 * math.exp(-0.5 * ((x - 15) / 0.18) ** 2)
        rows.append(f"{x},{y}")
    source.write_text("\n".join(rows) + "\n", encoding="utf-8")
    spec = tmp_path / "workflow.json"
    _write_spec(
        spec,
        [
            _task("parse-xrd", "adapter.parse", {
                "adapter_id": "stdlib.xrd-1d",
                "source": "data/original_received/xrd.xy",
            }),
            _task("peaks", "analysis.run", {
                "operation_id": "xrd.profile",
                "source_from": {"task_id": "parse-xrd", "relative_path": "scan_001.csv"},
                "parameters": {
                    "min_prominence": 5,
                    "min_distance_points": 3,
                    "wavelength_angstrom": 1.5406,
                    "x_axis_kind": "two_theta",
                },
            }, ["parse-xrd"]),
        ],
        "xrd-parse-peaks",
    )
    result = run_workflow_spec(project, spec, "xrd-chain-01")
    assert result["summary"]["status"] == "succeeded"
    assert result["tasks"]["peaks"]["result"]["peak_count"] == 1
    assert result["tasks"]["peaks"]["result"]["peaks"][0]["d_spacing_angstrom"] is not None


def test_xdi_parse_then_user_window_xanes_normalization(tmp_path: Path):
    project = tmp_path / "project"
    source = project / "data" / "original_received" / "fe.xdi"
    source.parent.mkdir(parents=True)
    lines = [
        "# XDI/1.0", "# Element.symbol: Fe", "# Element.edge: K",
        "# Column.1: energy eV", "# Column.2: mu", "#///", "# synthetic reference",
        "#---", "# energy mu",
    ]
    for index in range(101):
        energy = 7000 + index
        mu = 0.001 * index + 1.0 / (1.0 + math.exp(-(energy - 7050) / 2.0))
        lines.append(f"{energy} {mu}")
    source.write_text("\n".join(lines) + "\n", encoding="utf-8")
    spec = tmp_path / "workflow.json"
    _write_spec(
        spec,
        [
            _task("parse-xdi", "adapter.parse", {
                "adapter_id": "stdlib.xdi",
                "source": "data/original_received/fe.xdi",
            }),
            _task("normalize", "analysis.run", {
                "operation_id": "xas.xanes_normalization",
                "source_from": {"task_id": "parse-xdi", "relative_path": "spectrum.csv"},
                "parameters": {
                    "energy_column": "energy",
                    "mu_column": "mu",
                    "pre_edge_range": [7005, 7020],
                    "post_edge_range": [7080, 7095],
                    "edge_search_range": [7040, 7060],
                },
            }, ["parse-xdi"]),
        ],
        "xdi-normalization",
    )
    result = run_workflow_spec(project, spec, "xas-chain-01")
    assert result["summary"]["status"] == "succeeded"
    assert result["tasks"]["normalize"]["result"]["operation_id"] == "xas.xanes_normalization"
    assert result["tasks"]["normalize"]["result"]["edge_step"] > 0


def test_battery_cycle_metrics_are_explicitly_configured(tmp_path: Path):
    project = tmp_path / "project"
    source = project / "data" / "original_received" / "battery.csv"
    source.parent.mkdir(parents=True)
    source.write_text(
        "cycle,mode,capacity\n1,Charge,50\n1,Discharge,48\n2,Charge,52\n2,Discharge,49\n",
        encoding="utf-8",
    )
    spec = tmp_path / "workflow.json"
    _write_spec(
        spec,
        [
            _task("battery", "analysis.run", {
                "operation_id": "battery.cycle_metrics",
                "source": "data/original_received/battery.csv",
                "parameters": {
                    "cycle_column": "cycle",
                    "mode_column": "mode",
                    "capacity_column": "capacity",
                    "charge_labels": ["Charge"],
                    "discharge_labels": ["Discharge"],
                    "capacity_unit": "mAh",
                },
            }),
        ],
        "battery-cycle-metrics",
    )
    result = run_workflow_spec(project, spec, "battery-run-01")
    assert result["summary"]["status"] == "succeeded"
    assert result["tasks"]["battery"]["result"]["cycle_count"] == 2


def test_grouped_statistics_operation_is_explicitly_configured(tmp_path: Path):
    project = tmp_path / "project"
    source = project / "data" / "original_received" / "results.csv"
    source.parent.mkdir(parents=True)
    source.write_text(
        "condition,replicate,value\nA,r1,1\nA,r1,2\nA,r2,3\nA,r2,4\nB,r1,5\nB,r2,7\n",
        encoding="utf-8",
    )
    spec = tmp_path / "workflow.json"
    _write_spec(
        spec,
        [
            _task("statistics", "analysis.run", {
                "operation_id": "statistics.descriptive",
                "source": "data/original_received/results.csv",
                "parameters": {
                    "value_columns": ["value"],
                    "group_columns": ["condition"],
                    "replicate_column": "replicate",
                    "replicate_kind": "independent",
                    "units": {"value": "mAh g-1"},
                },
            }),
        ],
        "grouped-statistics",
    )
    result = run_workflow_spec(project, spec, "stats-run-01")
    assert result["summary"]["status"] == "succeeded"
    assert result["tasks"]["statistics"]["result"]["group_count"] == 2


def test_analysis_handler_rejects_undeclared_dependency_source(tmp_path: Path):
    project = tmp_path / "project"
    source = project / "data" / "original_received" / "eis.csv"
    source.parent.mkdir(parents=True)
    source.write_text(
        "Freq/Hz,Re(Z)/Ohm,Im(Z)/Ohm\n1000,5,-1\n100,8,-5\n10,12,-2\n",
        encoding="utf-8",
    )
    spec = tmp_path / "workflow.json"
    _write_spec(
        spec,
        [
            _task("parse", "adapter.parse", {
                "adapter_id": "stdlib.eis-table", "source": "data/original_received/eis.csv"
            }),
            _task("bad", "analysis.run", {
                "operation_id": "eis.screening_metrics",
                "source_from": {"task_id": "parse", "relative_path": "not-the-output.csv"},
            }),
        ],
        "bad-dependency-source",
    )
    # A task cannot consume an output from a task it has not declared as a dependency.
    import pytest

    with pytest.raises(ValueError, match="also be listed in depends_on"):
        run_workflow_spec(project, spec, "bad-source-01")


def test_analysis_reports_are_compacted_into_evidence_package(tmp_path: Path):
    project = tmp_path / "project"
    source = project / "data" / "original_received" / "eis.csv"
    source.parent.mkdir(parents=True)
    source.write_text(
        "Freq/Hz,Re(Z)/Ohm,Im(Z)/Ohm\n1000,5,-1\n100,8,-5\n10,12,-2\n1,14,-0.2\n",
        encoding="utf-8",
    )
    spec = tmp_path / "workflow.json"
    _write_spec(
        spec,
        [
            _task("parse-eis", "adapter.parse", {
                "adapter_id": "stdlib.eis-table",
                "source": "data/original_received/eis.csv",
            }),
            _task("metrics", "analysis.run", {
                "operation_id": "eis.screening_metrics",
                "source_from": {"task_id": "parse-eis", "relative_path": "eis_spectrum.csv"},
            }, ["parse-eis"]),
            _task("evidence", "analysis.run", {
                "operation_id": "evidence.package",
                "question": "Summarize the measured EIS screening features.",
                "reports": {
                    "eis_reports": [
                        {"task_id": "metrics", "relative_path": "eis_metrics.json"}
                    ]
                },
            }, ["metrics"]),
        ],
        "eis-evidence-package",
    )
    result = run_workflow_spec(project, spec, "eis-evidence-01")
    assert result["summary"]["status"] == "succeeded"
    package = result["tasks"]["evidence"]["result"]
    assert package["operation_id"] == "evidence.package"
    assert package["eis_report_count"] == 1
    assert package["eis_reports"][0]["operation_id"] == "eis.screening_metrics"
    assert package["source_report_refs"][0]["relative_path"] == "eis_metrics.json"
    package_output = next(
        item for item in result["tasks"]["evidence"]["outputs"]
        if item["path"].endswith("/evidence_package.json")
    )
    assert (project / package_output["path"]).is_file()
