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
    assert result["reader_version"] == "1.0.1"
    assert result["data"]["program_version"] == "CP2K version 2025.2"
    segment = result["data"]["scf_segments"][0]
    assert segment["convergence_state"] == "converged"
    assert segment["reported_converged_steps"] == 2
    assert segment["energy_unit"] == "a.u."
    assert segment["iterations"][0]["total_energy"] == pytest.approx(-453.3605987256)
    assert segment["iterations"][1]["energy_change"] == pytest.approx(-0.0517)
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
    assert result["status"] == "unsupported_format"
    assert result["data"] is None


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
    assert len(result["derived_artifacts"]) == 3
    assert sum(item["format_id"] == "csv_table" for item in result["derived_artifacts"]) == 1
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


def test_ot_cg_and_line_search_rows_preserve_only_source_change_values(tmp_path: Path):
    source = _write(
        tmp_path / "ot_cg_ls.out",
        _cp2k(body=(
            "  Step     Update method      Time    Convergence         Total energy    Change\n"
            "     1 OT CG       0.15E+00  1.0E-08  -453.3605987256 -4.53E+02\n"
            "     2 OT LS       0.10E+00                 -467.1228126140\n"
            "     3 OT CG       0.09E+00  1.0E-06  -467.1200000000  2.81E-03\n"
            "*** SCF run converged in 3 steps ***\n"
        )),
    )
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    rows = result["data"]["scf_segments"][0]["iterations"]
    assert [row["update_method"] for row in rows] == ["OT CG", "OT LS", "OT CG"]
    assert rows[0]["energy_change"] == pytest.approx(-453.0)
    assert rows[0]["energy_change_source"] == "cp2k_change_column"
    assert rows[1]["total_energy"] == pytest.approx(-467.1228126140)
    assert rows[1]["convergence"] is None
    assert rows[1]["energy_change"] is None
    assert rows[1]["energy_change_source"] is None
    assert rows[2]["energy_change"] == pytest.approx(2.81e-3)
    assert all(
        row["energy_change_source"] != "difference_of_consecutive_scf_table_energies"
        for row in rows
    )


def test_parenthesized_force_eval_unit_from_cp2k_2025_2_output_is_preserved(tmp_path: Path):
    line = "ENERGY| Total FORCE_EVAL ( MIXED ) energy (a.u.): -120.612670921735003"
    source = _write(tmp_path / "parenthesized-unit.out", _cp2k(energy_line=line))
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    record = result["data"]["force_eval_energies"][0]
    assert record["value"] == pytest.approx(-120.612670921735003)
    assert record["unit"] == "a.u."
    assert record["force_eval_label"] == "( MIXED ) energy"


def test_unknown_parenthesized_text_is_not_misclassified_as_energy_unit(tmp_path: Path):
    line = "ENERGY| Total FORCE_EVAL ( QS ) energy (custom annotation): -1.0"
    source = _write(tmp_path / "unknown-parenthetical.out", _cp2k(energy_line=line))
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    record = result["data"]["force_eval_energies"][0]
    assert record["unit"] is None
    assert "(custom annotation)" in record["force_eval_label"]


def test_two_singleton_reset_series_are_insufficient_and_create_no_outputs(tmp_path: Path):
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = _write(incoming / "singletons.out", _cp2k(body=(
        "  Step     Update method      Time    Convergence         Total energy    Change\n"
        "     1 OT DIIS    0.10E+00  1.0E-04  -10.0000000000 -1.00E+01\n"
        "     1 OT DIIS    0.10E+00  1.0E-05  -10.1000000000 -1.00E-01\n"
        "*** SCF run converged in 2 steps ***\n"
    )))
    manifest = register_inputs(project, source, source_class="computational_output")
    source_id = manifest["artifact_ids"][0]

    result = run_dft_operation(
        "dft.scf.convergence.plot", project_root=project, source_artifact_id=source_id
    )
    assert result["status"] == "insufficient_data"
    assert result["skipped_segments"]
    assert not (project / "data" / "derived" / "cp2k_scf_convergence").exists()
    assert not (project / "registry" / "analysis_runs").exists()
    artifact_records = list((project / "registry" / "artifacts").glob("*.json"))
    assert [json.loads(path.read_text(encoding="utf-8"))["artifact_id"] for path in artifact_records] == [source_id]


@pytest.mark.parametrize(
    ("fault_point", "expected_registered"),
    [
        ("after_first_artifact_registration", 1),
        ("after_subsequent_artifact_registration", 2),
        ("after_analysis_run_persistence", 2),
    ],
)
def test_scf_output_commit_is_recoverable_without_dangling_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    fault_point: str, expected_registered: int,
):
    pytest.importorskip("matplotlib")
    from data_analysis import artifact_store, dft_provenance, dft_operations

    monkeypatch.setattr(dft_operations, "attach_scf_source_data", lambda root, result: result)
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = _write(incoming / "retry.out", _cp2k())
    manifest = register_inputs(project, source, source_class="computational_output")
    source_id = manifest["artifact_ids"][0]

    real_register = artifact_store.register_derived_artifact
    real_persist = dft_provenance.persist_dft_analysis_run
    registration_count = 0
    injected = False

    def register_with_fault(*args, **kwargs):
        nonlocal registration_count, injected
        result = real_register(*args, **kwargs)
        registration_count += 1
        target_count = {
            "after_first_artifact_registration": 1,
            "after_subsequent_artifact_registration": 2,
        }.get(fault_point)
        if not injected and target_count == registration_count:
            injected = True
            raise RuntimeError(f"injected fault: {fault_point}")
        return result

    def persist_with_fault(*args, **kwargs):
        nonlocal injected
        result = real_persist(*args, **kwargs)
        if fault_point == "after_analysis_run_persistence" and not injected:
            injected = True
            raise RuntimeError(f"injected fault: {fault_point}")
        return result

    if fault_point == "after_analysis_run_persistence":
        monkeypatch.setattr(dft_provenance, "persist_dft_analysis_run", persist_with_fault)
    else:
        monkeypatch.setattr(artifact_store, "register_derived_artifact", register_with_fault)

    failed = run_dft_operation(
        "dft.scf.convergence.plot", project_root=project, source_artifact_id=source_id
    )
    assert failed["status"] == "artifact_recovery_required"
    journal_path = project / failed["recovery_journal_path"]
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    assert journal["status"] == "recovery_required"

    artifact_dir = project / "registry" / "artifacts"
    records_before_retry = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in artifact_dir.glob("*.json")
    ]
    derived_before_retry = [
        item for item in records_before_retry if item["artifact_id"] != source_id
    ]
    assert len(derived_before_retry) == expected_registered
    for record in derived_before_retry:
        stored = project / record["stored_relative_path"]
        assert stored.is_file()
        assert hashlib.sha256(stored.read_bytes()).hexdigest() == record["sha256"]

    events_path = project / "registry" / "events" / "events.jsonl"
    event_rows = [
        json.loads(line)
        for line in events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    event_ids = {
        item["artifact_id"] for item in event_rows
        if item.get("event_type") == "artifact_registered"
    }
    assert {item["artifact_id"] for item in derived_before_retry}.issubset(event_ids)

    if fault_point == "after_analysis_run_persistence":
        import matplotlib.pyplot as plt
        monkeypatch.setattr(
            plt, "subplots",
            lambda *args, **kwargs: pytest.fail("recovery must reuse staged bytes, not redraw plots"),
        )

    monkeypatch.setattr(artifact_store, "register_derived_artifact", real_register)
    monkeypatch.setattr(dft_provenance, "persist_dft_analysis_run", real_persist)
    recovered = run_dft_operation(
        "dft.scf.convergence.plot", project_root=project, source_artifact_id=source_id
    )
    assert recovered["status"] == "completed"
    assert len(recovered["derived_artifacts"]) == 2
    assert len(list(artifact_dir.glob("*.json"))) == len(recovered["derived_artifacts"]) + 1
    assert Path(recovered["analysis_run_path"]).is_file()


@pytest.mark.parametrize(
    "failure_mode",
    ["temporary_file_write", "atomic_replace"],
)
def test_scf_initial_journal_failure_preserves_retry_and_allows_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure_mode: str,
):
    pytest.importorskip("matplotlib")
    from data_analysis import dft_operations

    monkeypatch.setattr(dft_operations, "attach_scf_source_data", lambda root, result: result)
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = _write(incoming / "journal-init-retry.out", _cp2k())
    source_bytes = source.read_bytes()
    manifest = register_inputs(project, source, source_class="computational_output")
    source_id = manifest["artifact_ids"][0]
    source_sha = hashlib.sha256(source_bytes).hexdigest()

    target = (
        project / "data" / "derived" / "cp2k_scf_convergence"
        / f"{source_id}_{source_sha[:12]}"
    )
    artifact_dir = project / "registry" / "artifacts"
    events_path = project / "registry" / "events" / "events.jsonl"
    artifacts_before = sorted(path.name for path in artifact_dir.glob("*.json"))
    events_before = events_path.read_bytes()

    real_write_text = Path.write_text
    real_replace = Path.replace
    injected = False

    if failure_mode == "temporary_file_write":
        def fail_temporary_write(self, data, *args, **kwargs):
            nonlocal injected
            if (
                self.name.endswith(".json.tmp")
                and self.parent.name == ".operations"
                and not injected
            ):
                injected = True
                real_write_text(self, data[:16], *args, **kwargs)
                raise OSError("injected initial journal temporary-file write failure")
            return real_write_text(self, data, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", fail_temporary_write)
    else:
        def fail_initial_replace(self, destination):
            nonlocal injected
            if (
                self.name.endswith(".json.tmp")
                and self.parent.name == ".operations"
                and not injected
            ):
                injected = True
                raise OSError("injected initial journal atomic-replace failure")
            return real_replace(self, destination)

        monkeypatch.setattr(Path, "replace", fail_initial_replace)

    failed = run_dft_operation(
        "dft.scf.convergence.plot",
        project_root=project,
        source_artifact_id=source_id,
    )
    assert injected is True
    assert failed["status"] == "artifact_recovery_required"
    assert failed["output_directory_created"] is False
    assert failed["retryable"] is True
    journal_path = project / failed["recovery_journal_path"]
    assert journal_path.parent.name == ".operations"
    assert not journal_path.exists()
    assert journal_path.with_name(journal_path.name + ".tmp").is_file()
    assert not target.exists()
    assert sorted(path.name for path in artifact_dir.glob("*.json")) == artifacts_before
    assert events_path.read_bytes() == events_before

    # Restore the real filesystem methods before retrying the same operation.
    monkeypatch.setattr(Path, "write_text", real_write_text)
    monkeypatch.setattr(Path, "replace", real_replace)

    recovered = run_dft_operation(
        "dft.scf.convergence.plot",
        project_root=project,
        source_artifact_id=source_id,
    )
    assert recovered["status"] == "completed"
    assert len(recovered["derived_artifacts"]) == 2
    assert journal_path.is_file()
    assert json.loads(journal_path.read_text(encoding="utf-8"))["status"] == "completed"
    assert len(list(artifact_dir.glob("*.json"))) == len(artifacts_before) + 2


def test_scf_legacy_unjournaled_output_is_preserved_with_diagnostic_recovery_path(
    tmp_path: Path,
):
    pytest.importorskip("matplotlib")

    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = _write(incoming / "legacy-orphan.out", _cp2k())
    manifest = register_inputs(project, source, source_class="computational_output")
    source_id = manifest["artifact_ids"][0]
    source_record = json.loads(
        (project / "registry" / "artifacts" / f"{source_id}.json").read_text(encoding="utf-8")
    )
    source_sha = source_record["sha256"]
    target = (
        project / "data" / "derived" / "cp2k_scf_convergence"
        / f"{source_id}_{source_sha[:12]}"
    )
    target.mkdir(parents=True)
    preserved = target / "unrecognized-existing-output.bin"
    preserved.write_bytes(b"must not be deleted")

    first = run_dft_operation(
        "dft.scf.convergence.plot",
        project_root=project,
        source_artifact_id=source_id,
    )
    assert first["status"] == "artifact_recovery_required"
    recovery_path = first["recovery_journal_path"]
    diagnostic_path = project / recovery_path
    assert diagnostic_path.is_file()
    diagnostic = json.loads(diagnostic_path.read_text(encoding="utf-8"))
    assert diagnostic["stage"] == "legacy_unjournaled_staging"
    assert diagnostic["status"] == "recovery_required"
    assert diagnostic["last_error"]["entries"] == [preserved.name]
    assert preserved.read_bytes() == b"must not be deleted"

    second = run_dft_operation(
        "dft.scf.convergence.plot",
        project_root=project,
        source_artifact_id=source_id,
    )
    assert second["status"] == "artifact_recovery_required"
    assert second["recovery_journal_path"] == recovery_path
    assert preserved.read_bytes() == b"must not be deleted"
