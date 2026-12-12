from __future__ import annotations

import json
import pytest

from data_analysis.engine_results import (
    EngineResultError, consume_engine_artifacts, parse_engine_result,
)


def test_unknown_engine_fails_closed_and_never_defaults_to_cp2k(tmp_path):
    output = tmp_path / "anything.out"
    output.write_text("CP2K| ORCA|", encoding="utf-8")
    with pytest.raises(EngineResultError, match="unsupported engine_name"):
        parse_engine_result("unknown", output)


def test_orca_energy_frequency_and_imaginary_check(tmp_path):
    output = tmp_path / "sample.out"
    output.write_text(
        "Geometry Optimization\n"
        "THE OPTIMIZATION HAS CONVERGED\n"
        "FINAL SINGLE POINT ENERGY     -123.456789\n"
        "VIBRATIONAL FREQUENCIES\n"
        "  1:   -42.5 cm**-1\n"
        "  2:   123.4 cm**-1\n"
        "ORCA TERMINATED NORMALLY\n", encoding="utf-8"
    )
    result = parse_engine_result("orca", output, {"task_type": "opt+freq"})
    assert result["converged"] is True
    assert result["total_energy_hartree"] == pytest.approx(-123.456789)
    assert result["imaginary_frequency_count"] == 1
    assert result["imaginary_frequency_check"] == "imaginary_frequencies_present"
    assert result["producer_fields"]["task_type"] == "opt+freq"


def test_orca_missing_frequency_is_not_claimed_as_zero(tmp_path):
    output = tmp_path / "single.out"
    output.write_text("FINAL SINGLE POINT ENERGY -1.0\nORCA TERMINATED NORMALLY\n")
    result = parse_engine_result("orca", output)
    assert result["frequencies_cm-1"] == []
    assert result["imaginary_frequency_check"] == "not_available"


def test_lammps_thermo_stats_and_sha_provenance(tmp_path):
    log = tmp_path / "log.lammps"
    log.write_text(
        "LAMMPS (29 Sep 2021)\n"
        "Step Temp Press PotEng TotEng\n"
        "0 300 1.0 -10 -8\n"
        "100 310 1.5 -11 -9\n"
        "200 305 1.2 -10.5 -8.5\n"
        "Loop time of 1.0 on 1 procs\n", encoding="utf-8"
    )
    digest = "a" * 64
    result = parse_engine_result("lammps", log, {
        "ensemble": "NPT", "compile_packages": [{"name": "KSPACE", "sha256": digest}],
        "potential_files": [{"path": "Cu.eam", "sha256": digest}],
        "rdf_artifacts": [{"artifact_id": "ART-RDF"}],
    })
    assert result["ensemble"] == "NPT"
    assert result["step_count"] == 3
    assert result["statistics"]["Temp"]["mean"] == pytest.approx(305)
    assert result["provenance"]["potential_files"][0]["sha256"] == digest
    assert result["rdf_artifacts"][0]["artifact_id"] == "ART-RDF"


def test_invalid_provenance_sha_is_rejected(tmp_path):
    log = tmp_path / "log.lammps"
    log.write_text("Step Temp\n0 300\n")
    with pytest.raises(EngineResultError, match="invalid SHA-256"):
        parse_engine_result("lammps", log, {"potential_files": [{"sha256": "bad"}]})


def test_consumer_writes_standard_json_and_csv(tmp_path):
    output = tmp_path / "orca.out"
    output.write_text("FINAL SINGLE POINT ENERGY -1.25\nORCA TERMINATED NORMALLY\n")
    result = consume_engine_artifacts("orca", output, tmp_path / "derived")
    assert result["status"] == "parsed"
    assert json.loads((tmp_path / "derived/orca_analysis.json").read_text())["engine_name"] == "orca"
    assert (tmp_path / "derived/orca_analysis.csv").is_file()
    with pytest.raises(FileExistsError):
        consume_engine_artifacts("orca", output, tmp_path / "derived")



def test_summary_engine_mismatch_fails_closed(tmp_path):
    output = tmp_path / "orca.out"
    output.write_text("FINAL SINGLE POINT ENERGY -1.0\\n")
    with pytest.raises(EngineResultError, match="conflicts with requested engine_name"):
        parse_engine_result("orca", output, {"engine_name": "cp2k"})
