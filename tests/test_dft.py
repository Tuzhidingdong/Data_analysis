from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from data_analysis.inventory import detect_format
from data_analysis.dft_provenance import create_dft_analysis_run, package_normalized_dft_result

H = lambda text: hashlib.sha256(text.encode()).hexdigest()


def _detect(tmp_path: Path, name: str, content: str):
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return detect_format(path)


def test_cp2k_input_and_output_detection_is_content_based(tmp_path: Path):
    inp = "&GLOBAL\n PROJECT synthetic\n&END GLOBAL\n&FORCE_EVAL\n&END FORCE_EVAL\n"
    out = " CP2K| version string: CP2K version 2025.2\n PROGRAM STARTED AT synthetic\n ENERGY| Total FORCE_EVAL energy\n"
    assert _detect(tmp_path, "case.inp", inp)["format_id"] == "cp2k_input"
    assert _detect(tmp_path, "arbitrary.out", out)["format_id"] == "cp2k_output"
    assert _detect(tmp_path, "unrelated.out", "plain text report with no markers")["format_id"] == "unknown"


def test_pdos_and_cube_headers_are_recognized_but_cube_role_is_not_guessed(tmp_path: Path):
    pdos = "# Projected DOS for atomic kind H\n# MO Eigenvalue [a.u.] Occupation s p\n"
    cube = "synthetic cube\ncomment\n1 0.0 0.0 0.0\n2 0.5 0.0 0.0\n2 0.0 0.5 0.0\n2 0.0 0.0 0.5\n1 1 0.0 0.0 0.0\n0.1 0.2\n"
    assert _detect(tmp_path, "H.pdos", pdos)["format_id"] == "cp2k_pdos"
    result = _detect(tmp_path, "density.cube", cube)
    assert result["format_id"] == "gaussian_cube"
    assert any("role requires explicit source metadata" in note for note in result["notes"])
    assert _detect(tmp_path, "bad.cube", "not a cube file")["format_id"] == "unknown"


def test_force_table_requires_all_explicit_mapping_and_vector_columns(tmp_path: Path):
    header = "displacement_id,atom_index,force_x,force_y,force_z,unit\n"
    assert _detect(tmp_path, "forces.csv", header)["format_id"] == "finite_displacement_force_table"
    assert _detect(tmp_path, "forces.txt", "atom,fx,fy,fz\n")["format_id"] == "delimited_text"


def test_dft_analysis_run_links_all_artifacts_and_hashes():
    run = create_dft_analysis_run(
        operation_id="dft.provenance.package",
        operation_version="1.0.0",
        input_artifacts=[{"artifact_id":"ART-IN","sha256":H("input"),"role":"cp2k_input","format_id":"cp2k_input"}],
        output_artifacts=[{"artifact_id":"ART-OUT","sha256":H("output"),"role":"cp2k_output","format_id":"cp2k_output"}],
        parameters={"run_type":"ENERGY_FORCE","cutoff_unit":"Ry"},
        software={"cp2k":"2025.2","data-analysis":"0.1.0"},
        structure_artifact_id="ART-STRUCT",
        structure_sha256=H("structure"),
        approved_model_sha256=H("model"),
        upstream_job_reference="job-123",
        parser_id="chem-scitoolkit.CP2KParser",
        parser_version="0.1.0",
        units={"energy":"hartree","force":"hartree/bohr"},
        assumptions=["synthetic fixture"],
        warnings=["synthetic warning"],
        qc_status="passed_with_warnings",
        source_locators=[{"artifact_id":"ART-OUT","record":"final_energy"}],
    )
    assert run["input_artifact_ids"] == ["ART-IN"]
    assert run["output_artifact_ids"] == ["ART-OUT"]
    assert run["input_hashes"]["ART-IN"] == H("input")
    assert run["output_hashes"]["ART-OUT"] == H("output")
    assert run["dft_provenance"]["structure_sha256"] == H("structure")
    assert run["dft_provenance"]["approved_model_sha256"] == H("model")
    assert run["dft_provenance"]["upstream_job_reference"] == "job-123"
    assert run["dft_provenance"]["qc_status"] == "passed_with_warnings"
    assert len(run["cache_key"]) == 64


def test_dft_analysis_run_rejects_missing_or_invalid_hashes_and_unjustified_success():
    with pytest.raises(ValueError, match="at least one input"):
        create_dft_analysis_run(operation_id="x", operation_version="1", input_artifacts=[],
                                output_artifacts=[], parameters={}, software={})
    with pytest.raises(ValueError, match="valid SHA-256"):
        create_dft_analysis_run(operation_id="x", operation_version="1",
                                input_artifacts=[{"artifact_id":"ART","sha256":"bad"}],
                                output_artifacts=[], parameters={}, software={})
    with pytest.raises(ValueError, match="requires at least one output"):
        create_dft_analysis_run(operation_id="x", operation_version="1",
                                input_artifacts=[{"artifact_id":"ART","sha256":H("i")}],
                                output_artifacts=[], parameters={}, software={})


def test_normalized_result_envelope_requires_a_source_linked_analysis_run():
    run = create_dft_analysis_run(
        operation_id="dft.provenance.package", operation_version="1.0.0",
        input_artifacts=[{"artifact_id":"IN","sha256":H("i")}],
        output_artifacts=[{"artifact_id":"OUT","sha256":H("o")}],
        parameters={}, software={"cp2k":"unknown"},
    )
    result = package_normalized_dft_result({"final_energy_hartree":-1.0}, analysis_run=run)
    assert result["analysis_run_id"] == run["analysis_run_id"]
    assert result["normalized_result"]["final_energy_hartree"] == -1.0
    assert result["input_hashes"] == run["input_hashes"]
