from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from data_analysis.dft_operations import list_dft_operations, run_dft_operation
from data_analysis.dft_readers import list_dft_readers, read_dft_file
from data_analysis.register import register_inputs


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _cp2k(*, energy_line: str = "ENERGY| Total FORCE_EVAL ( QS ) energy [hartree] -453.3605987256",
          body: str | None = None, ending: str = "PROGRAM ENDED AT fixture") -> str:
    rows = body or (
        "  Step     Update method      Time    Convergence         Total energy    Change\n"
        "     1 OT DIIS     0.15E+00  10.1  0.02378927  -453.3605987256 -4.53E+02\n"
        "     2 OT DIIS     0.26E+00   6.9  0.00001000  -453.4123456789 -5.17E-02\n"
        "*** SCF run converged in    2 steps ***\n"
    )
    return (
        " CP2K| version string: CP2K version 2025.2\n"
        " GLOBAL| Run type ENERGY\n"
        " PROGRAM STARTED AT fixture\n"
        " SCF WAVEFUNCTION OPTIMIZATION\n"
        + rows
        + energy_line + "\n"
        + ending + "\n"
    )


def test_cp2k_output_reader_is_built_in_and_registered(tmp_path: Path):
    source = _write(tmp_path / "calc.out", _cp2k())
    readers = list_dft_readers("cp2k_output")
    assert readers[0]["reader_id"] == "stdlib-cp2k-out"
    assert readers[0]["available"] is True

    result = read_dft_file(source)
    assert result["status"] == "parsed"
    assert result["reader_id"] == "stdlib-cp2k-out"
    assert result["data"]["program_version"] == "CP2K version 2025.2"
    segment = result["data"]["scf_segments"][0]
    assert segment["convergence_state"] == "converged"
    assert segment["reported_converged_steps"] == 2
    assert segment["energy_unit"] == "a.u."
    assert segment["iterations"][0]["total_energy"] == pytest.approx(-453.3605987256)
    assert segment["iterations"][1]["energy_change"] == pytest.approx(-0.0517469533)
    assert segment["iterations"][1]["energy_change_source"] == "cp2k_change_column"
    assert result["data"]["force_eval_energies"][0]["unit"] == "hartree"
    assert segment["iterations"][0]["source_line_number"] > segment["start_line_number"]


@pytest.mark.parametrize(
    ("line", "unit"),
    [
        ("ENERGY| Total FORCE_EVAL ( QS ) energy [a.u.]: -1.0000000000", "a.u."),
        ("ENERGY| Total FORCE_EVAL ( QS ) energy [hartree] -1.0000000000", "hartree"),
        ("ENERGY| Total FORCE_EVAL ( QS ) energy [eV] -27.211386", "eV"),
        ("ENERGY| Total FORCE_EVAL ( QS ) energy [kcalmol] -627.509", "kcalmol"),
        ("ENERGY| Total FORCE_EVAL ( QS ) energy: -1.0000000000", None),
    ],
)
def test_force_eval_energy_label_formats_are_preserved_without_unit_guessing(tmp_path: Path, line: str, unit: str | None):
    source = _write(tmp_path / "calc.out", _cp2k(energy_line=line))
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    energy = result["data"]["force_eval_energies"][0]
    assert energy["unit"] == unit
    assert energy["energy_definition"] == "Total FORCE_EVAL energy"
    # The SCF table unit remains the CP2K atomic-unit convention, independent
    # of the configurable unit on the separate summary-energy line.
    assert result["data"]["scf_segments"][0]["energy_unit"] == "a.u."


def test_restart_runs_and_multiple_scf_blocks_remain_separate(tmp_path: Path):
    first = _cp2k(body=(
        "  Step     Update method      Time    Convergence         Total energy    Change\n"
        "     1 Broy./Diag.  0.1  0.1  0.4 -10.0 -1.0\n"
        "     2 Broy./Diag.  0.1  0.1  0.2 -10.1 -0.1\n"
        "*** SCF run converged in 2 steps ***\n"
    ), energy_line="ENERGY| Total FORCE_EVAL ( QS ) energy [hartree] -10.1")
    second = (
        " CP2K| version string: CP2K version 2025.2\n"
        " GLOBAL| Run type ENERGY\n"
        " PROGRAM STARTED AT restart\n"
        " SCF WAVEFUNCTION OPTIMIZATION\n"
        "  Step     Update method      Time    Convergence         Total energy    Change\n"
        "     1 Broy./Diag.  0.1  0.1  0.3 -20.0 -2.0\n"
        "     2 Broy./Diag.  0.1  0.1  0.1 -20.2 -0.2\n"
        "*** SCF run converged in 2 steps ***\n"
        "ENERGY| Total FORCE_EVAL ( QS ) energy [eV] -550.0\n"
        "PROGRAM ENDED AT restart\n"
    )
    # The first run has two explicit SCF blocks to ensure no in-place overwrite.
    first = first.replace(
        "ENERGY| Total FORCE_EVAL",
        "SCF WAVEFUNCTION OPTIMIZATION\n"
        "  Step     Update method      Time    Convergence         Total energy    Change\n"
        "     1 Broy./Diag.  0.1  0.1  0.3 -11.0 -1.0\n"
        "     2 Broy./Diag.  0.1  0.1  0.1 -11.2 -0.2\n"
        "*** SCF run converged in 2 steps ***\n"
        "ENERGY| Total FORCE_EVAL",
        1,
    )
    source = _write(tmp_path / "restart.out", first + second)
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    segments = result["data"]["scf_segments"]
    assert len(segments) == 3
    assert [item["run_index"] for item in segments] == [1, 1, 2]
    assert len({item["segment_id"] for item in segments}) == 3
    assert len({item["source_line_number"] for seg in segments for item in seg["iterations"]}) == 6
    assert result["data"]["run_contexts"][0]["termination_state"] == "normal_termination"
    assert result["data"]["run_contexts"][1]["termination_state"] == "normal_termination"


def test_unconverged_and_interrupted_states_are_not_inferred_from_filename(tmp_path: Path):
    source = _write(tmp_path / "looks_successful.out", _cp2k(
        body=(
            "  Step     Update method      Time    Convergence         Total energy    Change\n"
            "     1 Broy./Diag.  0.1  0.1  0.5 -10.0 -1.0\n"
            "*** SCF run NOT converged ***\n"
        ),
        ending="",
    ))
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    segment = result["data"]["scf_segments"][0]
    assert segment["convergence_state"] == "not_converged"
    assert segment["termination_state"] == "incomplete_or_unknown"
    assert "program_termination_state" in result["data"]["missing_fields"]


def test_missing_fields_are_explicit_and_no_synthetic_records_are_created(tmp_path: Path):
    source = _write(
        tmp_path / "partial.out",
        "CP2K| version string: CP2K version 2025.2\n"
        "PROGRAM STARTED AT fixture\n"
        "SCF WAVEFUNCTION OPTIMIZATION\n"
        "SCF run NOT converged\n",
    )
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    assert result["data"]["scf_segments"][0]["iterations"] == []
    assert "total_force_eval_energy" in result["data"]["missing_fields"]
    assert "scf_iteration_energies" in result["data"]["missing_fields"]


def test_damage_to_recognized_energy_record_is_parse_failed(tmp_path: Path):
    source = _write(tmp_path / "broken.out", _cp2k(
        energy_line="ENERGY| Total FORCE_EVAL ( QS ) energy [hartree] NaN",
    ))
    result = read_dft_file(source)
    assert result["status"] == "parse_failed"
    assert "malformed Total FORCE_EVAL energy line" in result["error"]


def test_warning_and_abort_markers_are_preserved(tmp_path: Path):
    source = _write(
        tmp_path / "aborted.out",
        "CP2K| version string: CP2K version 2025.2\n"
        "PROGRAM STARTED AT fixture\n"
        "*** WARNING in qs_scf.F: synthetic warning\n"
        "*** ERROR in qs_scf.F: synthetic abort\n"
        "PROGRAM STOPPED IN qs_scf.F\n",
    )
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    assert result["data"]["termination_state"] == "aborted"
    assert result["data"]["warnings"][0]["line_number"] == 3
    assert result["data"]["errors"][0]["line_number"] == 4
    assert "program_termination_state" not in result["data"]["missing_fields"]


def test_generic_energy_prose_is_not_treated_as_force_eval_energy(tmp_path: Path):
    source = _write(
        tmp_path / "prose.out",
        "CP2K| version string: CP2K version 2025.2\n"
        "The total energy of the previous step was -123.4 eV.\n"
        "PROGRAM ENDED AT fixture\n",
    )
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    assert result["data"]["force_eval_energies"] == []
    assert "total_force_eval_energy" in result["data"]["missing_fields"]


def test_scf_plot_creates_derived_artifacts_and_preserves_source(tmp_path: Path):
    pytest.importorskip("matplotlib")
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = _write(incoming / "cp2k.out", _cp2k())
    source_bytes = source.read_bytes()
    manifest = register_inputs(project, source, source_class="computational_output")
    source_id = manifest["artifact_ids"][0]
    source_hash = hashlib.sha256(source_bytes).hexdigest()

    descriptor = next(
        item for item in list_dft_operations()
        if item["operation_id"] == "dft.scf.convergence.plot"
    )
    assert descriptor["status"] == "implemented"
    result = run_dft_operation(
        "dft.scf.convergence.plot",
        project_root=project,
        source_artifact_id=source_id,
    )

    assert result["status"] == "completed"
    assert result["source_sha256"] == source_hash
    assert len(result["derived_artifacts"]) == 2
    assert result["quality_status"] == "not_assessed"
    assert source.read_bytes() == source_bytes
    image_record = next(item for item in result["derived_artifacts"] if item["format_id"] == "png_image")
    image_path = project / image_record["stored_relative_path"]
    assert image_path.is_file() and image_path.stat().st_size > 100
    records = next(item for item in result["derived_artifacts"] if item["format_id"] == "json_records")
    payload = json.loads((project / records["stored_relative_path"]).read_text(encoding="utf-8"))
    assert payload["source_artifact_id"] == source_id
    assert payload["scf_segments"][0]["iterations"][0]["locator"]["line_number"]
    assert result["analysis_run_path"]
    assert run_dft_operation(
        "dft.scf.convergence.plot", project_root=project, source_artifact_id=source_id
    )["status"] == "output_conflict"


def test_no_plot_is_generated_when_units_or_iterations_are_insufficient(tmp_path: Path):
    pytest.importorskip("matplotlib")
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = _write(incoming / "cp2k.out", _cp2k(
        body="SCF run converged in 0 steps\n",
        energy_line="ENERGY| Total FORCE_EVAL ( QS ) energy -10.0",
    ))
    manifest = register_inputs(project, source, source_class="computational_output")
    source_id = manifest["artifact_ids"][0]
    result = run_dft_operation(
        "dft.scf.convergence.plot", project_root=project, source_artifact_id=source_id
    )
    assert result["status"] == "insufficient_data"
    assert result["skipped_segments"]
    assert not (project / "data" / "derived" / "cp2k_scf_convergence").exists()
