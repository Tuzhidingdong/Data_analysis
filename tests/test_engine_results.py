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
        "Geometry Optimization Run\n"
        " *                GEOMETRY OPTIMIZATION CYCLE  1                *\n"
        "***********************HURRAY********************\n"
        "***        THE OPTIMIZATION HAS CONVERGED     ***\n"
        "*************************************************\n"
        "FINAL SINGLE POINT ENERGY     -123.456789\n"
        "-----------------------\n"
        "VIBRATIONAL FREQUENCIES\n"
        "-----------------------\n"
        "  1:   -42.5 cm**-1\n"
        "  2:   123.4 cm**-1\n"
        "ORCA TERMINATED NORMALLY\n", encoding="utf-8"
    )
    result = parse_engine_result("orca", output, {"task_type": "opt+freq"})
    assert result["converged"] is True
    assert result["task_types"] == ["frequency", "geometry_optimization"]
    assert result["total_energy_hartree"] == pytest.approx(-123.456789)
    assert result["imaginary_frequency_count"] == 1
    assert result["imaginary_frequency_check"] == "imaginary_frequencies_present"
    assert result["producer_fields"]["task_type"] == "opt+freq"


def test_orca_sp_citation_banner_does_not_create_opt_or_frequency_stages(tmp_path):
    # Verbatim excerpts from a public ORCA 5.0.1 SP log. Its citation banner
    # mentions TS optimization, while its SCF settings include "Reset frequency";
    # neither phrase indicates that this job ran an optimization or frequency task.
    output = tmp_path / "orca_5_0_1_sp.out"
    output.write_text(
        "                         Program Version 5.0.1 -  RELEASE  -\n"
        "We gratefully acknowledge several colleagues who have allowed us to\n"
        "interface, adapt or use parts of their codes:\n"
        "   Stefan Grimme, W. Hujo, H. Kruse, P. Pracht,  : VdW corrections, initial TS optimization,\n"
        "                  C. Bannwarth, S. Ehlert          DFT functionals, gCP, sTDA/sTD-DF\n"
        "Your calculation uses the libint2 library for the computation of 2-el integrals\n"
        "For citations please refer to: http://libint.valeyev.net\n"
        "Your ORCA version has been built with support for libXC version: 5.1.0\n"
        "For citations please refer to: https://tddft.org/programs/libxc/\n"
        "SCF Procedure:\n"
        " Integral package                     .... SHARK and LIBINT hybrid scheme\n"
        " Reset frequency        DirectResetFreq ....    20\n"
        "Integral Threshold     Thresh          ....  1.000e-10 Eh\n"
        "|  2> ! SP r2SCAN-3c CPCM\n"
        "                        ****************************\n"
        "                        * Single Point Calculation *\n"
        "                        ****************************\n"
        "FINAL SINGLE POINT ENERGY      -216.501797288538\n"
        "                             ****ORCA TERMINATED NORMALLY****\n",
        encoding="utf-8",
    )

    result = parse_engine_result("orca", output)

    assert "geometry_optimization" not in result["task_types"]
    assert "frequency" not in result["task_types"]
    assert result["task_types"] == ["single_point"]
    assert result["converged"] is True
    assert result["terminated_normally"] is True
    assert result["total_energy_hartree"] == pytest.approx(-216.501797288538)


def test_orca_static_single_point_summary_remains_authoritative(tmp_path):
    output = tmp_path / "orca_5_0_1_sp_with_summary.out"
    output.write_text(
        "                         Program Version 5.0.1 -  RELEASE  -\n"
        "We gratefully acknowledge several colleagues who have allowed us to\n"
        "interface, adapt or use parts of their codes:\n"
        "   Stefan Grimme, W. Hujo, H. Kruse, P. Pracht,  : VdW corrections, initial TS optimization,\n"
        " Reset frequency        DirectResetFreq ....    20\n"
        "FINAL SINGLE POINT ENERGY      -216.501797288538\n"
        "                             ****ORCA TERMINATED NORMALLY****\n",
        encoding="utf-8",
    )
    result = parse_engine_result("orca", output, {"task_type": "STATIC_SINGLE_POINT"})

    assert result["task_types"] == ["single_point"]
    assert result["converged"] is True
    assert result["producer_fields"]["task_type"] == "STATIC_SINGLE_POINT"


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

def test_orca_explicit_frequency_task_is_not_reclassified_as_single_point(tmp_path):
    output = tmp_path / "declared_freq.out"
    output.write_text(
        "FINAL SINGLE POINT ENERGY -1.0\\n"
        "ORCA TERMINATED NORMALLY\\n",
        encoding="utf-8",
    )
    result = parse_engine_result("orca", output, {"task_type": "FREQ"})
    assert result["task_types"] == ["frequency"]
    assert result["frequencies_cm-1"] == []
    assert result["imaginary_frequency_check"] == "not_available"
    assert result["converged"] is True
