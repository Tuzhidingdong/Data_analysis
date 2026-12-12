from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

from data_analysis.engine_postprocess import analyze_engine_results, plot_engine_results
from data_analysis.engine_results import EngineResultError
from data_analysis.pipeline_api import analyze, plot


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _register_source(project: Path, source: Path) -> str:
    from data_analysis.register import register_inputs

    receipt = register_inputs(project, source, source_class="computational_output")
    return receipt["artifact_ids"][0]


def _plotting_available():
    pytest.importorskip("matplotlib")
    pytest.importorskip("PIL")
    from data_analysis.figure_style import FigureStyleError, load_style_profile, resolve_font_family
    try:
        resolve_font_family(load_style_profile())
    except FigureStyleError:
        pytest.skip("No authorized Arial/Liberation Sans figure font is installed")


def _assert_figure_contract(item: dict, project_root: Path) -> None:
    manifest_path = Path(item["manifest_path"])
    preflight_path = Path(item["preflight_report_path"])
    source_path = project_root / item["source_data"]["path"]
    assert manifest_path.is_file()
    assert preflight_path.is_file()
    assert source_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["source_data"]["sha256"] == hashlib.sha256(source_path.read_bytes()).hexdigest()
    assert manifest["outputs"]
    assert set(manifest["outputs"]) == {"tiff", "svg"}
    assert all(Path(record["path"]).is_file() for record in manifest["outputs"].values())
    assert json.loads(preflight_path.read_text(encoding="utf-8"))["status"] in {"PASS", "WARN", "FAIL"}


def test_orca_analysis_standardizes_sp_energy_and_thermochemistry(tmp_path: Path):
    output = _write(
        tmp_path / "sp.out",
        "Program Version 5.0.1\n"
        "FINAL SINGLE POINT ENERGY -216.501797288538\n"
        "ORCA TERMINATED NORMALLY\n",
    )
    result = analyze_engine_results(
        "orca", output, tmp_path / "derived",
        {"task_type": "SP", "thermochemistry": {
            "gibbs_free_energy": {"value": -216.4, "unit": "hartree"},
            "entropy": {"value": 0.0012, "unit": "hartree/K"},
        }},
    )
    summary = result["summary"]
    assert summary["task_types"] == ["single_point"]
    assert summary["converged"] is True
    assert summary["total_energy_hartree"] == pytest.approx(-216.501797288538)
    assert {row["quantity"] for row in summary["thermochemistry"]} == {
        "gibbs_free_energy", "entropy"
    }
    with (tmp_path / "derived" / "orca_postprocess.csv").open(encoding="utf-8") as stream:
        records = list(csv.DictReader(stream))
    assert any(row["quantity"] == "total_energy" for row in records)
    assert any(row["quantity"] == "gibbs_free_energy" for row in records)


def test_orca_opt_and_freq_make_trace_and_stick_figures_with_source_data(tmp_path: Path):
    _plotting_available()
    output = _write(
        tmp_path / "opt_freq.out",
        "Program Version 5.0.1\n"
        "GEOMETRY OPTIMIZATION CYCLE 1\n"
        "FINAL SINGLE POINT ENERGY -10.25\n"
        "MAXIMUM GRADIENT = 0.012\n"
        "GEOMETRY OPTIMIZATION CYCLE 2\n"
        "FINAL SINGLE POINT ENERGY -10.75\n"
        "MAXIMUM GRADIENT = 0.002\n"
        "THE OPTIMIZATION HAS CONVERGED\n"
        "VIBRATIONAL FREQUENCIES\n"
        "  1: -42.5 cm**-1\n"
        "  2: 123.4 cm**-1\n"
        "ORCA TERMINATED NORMALLY\n",
    )
    project = tmp_path / "project"
    artifact_id = _register_source(project, output)
    result = plot_engine_results(
        "orca", output, tmp_path / "analysis",
        project_root=project, source_artifact_ids=[artifact_id],
        summary={"task_type": "OPT+FREQ"}, export_mode="draft",
    )
    assert result["status"] == "completed"
    assert {item["plot_type"] for item in []} == set()
    assert len(result["figures"]) == 2
    assert result["not_available"] == []
    for figure in result["figures"]:
        _assert_figure_contract(figure, project)
    summary = json.loads(Path(result["analysis_json"]).read_text(encoding="utf-8"))
    assert summary["imaginary_frequency_check"] == "imaginary_frequencies_present"
    assert summary["imaginary_frequency_count"] == 1


def test_orca_declared_freq_without_frequency_data_is_not_available(tmp_path: Path):
    output = _write(
        tmp_path / "incomplete_freq.out",
        "FINAL SINGLE POINT ENERGY -1.0\nORCA TERMINATED NORMALLY\n",
    )
    result = analyze_engine_results("orca", output, tmp_path / "derived", {"task_type": "FREQ"})
    summary = result["summary"]
    assert summary["task_types"] == ["frequency"]
    assert summary["frequencies"] == []
    assert summary["imaginary_frequency_check"] == "not_available"
    assert result["status"] == "parsed"


def test_lammps_thermo_second_half_statistics_and_sha_provenance(tmp_path: Path):
    log = _write(
        tmp_path / "log.lammps",
        "LAMMPS (29 Sep 2025)\n"
        "Step Temp PotEng TotEng Press\n"
        "0 300 -10 -8 1.0\n"
        "100 310 -11 -9 1.5\n"
        "200 305 -10.5 -8.5 1.2\n"
        "300 302 -10.2 -8.2 1.1\n"
        "Loop time of 1.0 on 1 procs\n",
    )
    digest = hashlib.sha256(b"potential").hexdigest()
    package_digest = hashlib.sha256(b"compile package").hexdigest()
    result = analyze_engine_results(
        "lammps", log, tmp_path / "derived",
        {
            "ensemble": "NPT", "units": "metal",
            "compile_packages": [{"name": "KSPACE", "sha256": package_digest}],
            "potential_files": [{"path": "Cu.eam", "sha256": digest}],
        },
    )
    summary = result["summary"]
    assert summary["lammps_version"] == "29 Sep 2025"
    assert summary["statistics"]["Temp"]["second_half_mean"] == pytest.approx(303.5)
    assert summary["statistics"]["PotEng"]["second_half_mean"] == pytest.approx(-10.35)
    assert summary["provenance"]["compile_packages"][0]["sha256"] == package_digest
    assert summary["provenance"]["potential_files"][0]["sha256"] == digest
    assert result["analysis_csv"]


def test_lammps_thermo_plot_has_source_data_manifest_and_explicit_missing_trajectory(tmp_path: Path):
    _plotting_available()
    log = _write(
        tmp_path / "log.lammps",
        "LAMMPS (29 Sep 2025)\n"
        "Step Temp PotEng TotEng Press\n"
        "0 300 -10 -8 1.0\n"
        "100 310 -11 -9 1.5\n"
        "200 305 -10.5 -8.5 1.2\n"
        "300 302 -10.2 -8.2 1.1\n"
        "Loop time of 1.0 on 1 procs\n",
    )
    project = tmp_path / "project"
    artifact_id = _register_source(project, log)
    result = plot_engine_results(
        "lammps", log, tmp_path / "analysis",
        project_root=project, source_artifact_ids=[artifact_id],
        summary={"units": "metal"}, export_mode="draft",
    )
    assert result["status"] == "completed"
    assert result["trajectory_status"] == "trajectory_not_provided"
    assert any(item["status"] == "trajectory_not_provided"
               for item in result["not_available"])
    assert len(result["figures"]) == 1
    _assert_figure_contract(result["figures"][0], project)


def test_pipeline_api_unknown_engine_fails_closed_for_analyze_and_plot(tmp_path: Path):
    source = _write(tmp_path / "unknown.out", "CP2K| ORCA|")
    with pytest.raises(EngineResultError, match="unsupported engine_name"):
        analyze("unknown", source, tmp_path / "analysis")
    with pytest.raises(EngineResultError, match="unsupported engine_name"):
        plot(
            "unknown", source, tmp_path / "analysis",
            project_root=tmp_path, source_artifact_ids=["ART-NOT-USED"],
        )
