from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from data_analysis import md_operations, md_readers
from data_analysis.cp2k_md_metadata import (
    CP2KMetadataError,
    _parse_cp2k_text,
    _scan_cp2k_output,
    _scan_xyz,
    resolve_cp2k_md_metadata,
)
from data_analysis.artifact_store import resolve_artifact_path
from data_analysis.register import register_inputs


CP2K_INPUT = """&GLOBAL
  PROJECT cp2k_md_metadata_fixture
  RUN_TYPE MD
&END GLOBAL
&FORCE_EVAL
  &SUBSYS
    &CELL
      ABC [angstrom] 10.0 10.0 10.0
      PERIODIC XYZ
    &END CELL
    &KIND H
      ELEMENT H
    &END KIND
    &KIND O
      ELEMENT O
    &END KIND
  &END SUBSYS
&END FORCE_EVAL
&MOTION
  &MD
    TIMESTEP [fs] 0.5
    ENSEMBLE NVE
  &END MD
  &PRINT
    &TRAJECTORY
      UNIT angstrom
      &EACH
        MD 2
      &END EACH
    &END TRAJECTORY
  &END PRINT
&END MOTION
"""

POSITION_XYZ = """2
i = 0, time = 0.0
H 0.0 0.0 0.0
O 1.0 0.0 0.0
2
i = 2, time = 1.0
H 0.1 0.0 0.0
O 1.1 0.0 0.0
2
i = 4, time = 2.0
H 0.2 0.0 0.0
O 1.2 0.0 0.0
"""

CP2K_OUTPUT = """CP2K VERSION 2025.2
 PROGRAM STARTED AT 2026-11-29
 GLOBAL| Run type MD
 MD| Time step [fs] : 0.5
 MD| Ensemble NVE
 CELL| Periodicity: XYZ
 CELL| Vector a [angstrom]: 10.0 0.0 0.0
 CELL| Vector b [angstrom]: 0.0 10.0 0.0
 CELL| Vector c [angstrom]: 0.0 0.0 10.0
 MODULE QUICKSTEP: ATOMIC COORDINATES IN ANGSTROM

   Atom Kind Element         X             Y             Z       Z(eff)     Mass
      1    1 H     1      0.000000      0.000000      0.000000   1.0000   1.0079
      2    2 O     8      1.000000      0.000000      0.000000   6.0000  15.9994

 PROGRAM ENDED AT 2026-11-29
"""

CP2K_ENER = """# Step Nr. Time[fs] Kin.[a.u.] Temp[K] Pot.[a.u.] Cons Qty[a.u.]
0 0.0 0.001 300.0 -10.0 -9.999
2 1.0 0.001 300.0 -10.0 -9.999
4 2.0 0.001 300.0 -10.0 -9.999
"""


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_fixture(tmp_path: Path, *, with_output: bool = True, with_energy: bool = True):
    files = {}
    files["input"] = tmp_path / "job.inp"
    files["input"].write_text(CP2K_INPUT, encoding="utf-8")
    files["positions"] = tmp_path / "positions.xyz"
    files["positions"].write_text(POSITION_XYZ, encoding="utf-8")
    if with_output:
        files["output"] = tmp_path / "job.out"
        files["output"].write_text(CP2K_OUTPUT, encoding="utf-8")
    if with_energy:
        files["energy"] = tmp_path / "job.ener"
        files["energy"].write_text(CP2K_ENER, encoding="utf-8")
    return files


def _descriptors(files, *, job_reference="JOB-172158"):
    roles_and_formats = {
        "input": ("input", "cp2k_input"),
        "output": ("output", "cp2k_output"),
        "energy": ("energy_trajectory", "cp2k_energy_trajectory"),
        "positions": ("position_trajectory", "xyz_trajectory"),
    }
    result = []
    for key, path in files.items():
        role, format_id = roles_and_formats[key]
        result.append({
            "artifact_id": f"ART-{key.upper()}",
            "sha256": _sha(path),
            "format_id": format_id,
            "role": role,
            "path": str(path.resolve()),
            "job_reference": job_reference,
        })
    return result


def test_cp2k_input_reader_extracts_units_defaults_and_md_sampling(tmp_path: Path):
    path = tmp_path / "job.inp"
    path.write_text(CP2K_INPUT, encoding="utf-8")
    result = _parse_cp2k_text(path, source_kind="input")

    assert result["run_type"] == "MD"
    assert result["timestep_fs"] == pytest.approx(0.5)
    assert result["timestep_status"] == "extracted"
    assert result["ensemble"] == "NVE"
    assert result["trajectory_unit"] == "ANGSTROM"
    assert result["trajectory_stride"] == 2
    assert result["trajectory_stride_status"] == "extracted"
    assert result["periodic"] == "XYZ"
    assert result["cell"]["dimensions_angstrom"] == pytest.approx([10, 10, 10, 90, 90, 90])
    assert result["kind_elements"] == {"H": "H", "O": "O"}


def test_input_defaults_are_explicitly_marked(tmp_path: Path):
    text = CP2K_INPUT.replace("TIMESTEP [fs] 0.5\n", "").replace("ENSEMBLE NVE\n", "")
    text = text.replace("      UNIT angstrom\n", "").replace("        MD 2\n", "")
    path = tmp_path / "defaults.inp"
    path.write_text(text, encoding="utf-8")
    result = _parse_cp2k_text(path, source_kind="input")

    assert result["timestep_fs"] == pytest.approx(0.5)
    assert result["timestep_status"] == "defaulted"
    assert result["ensemble"] == "NVE"
    assert result["ensemble_status"] == "defaulted"
    assert result["trajectory_unit"] == "ANGSTROM"
    assert result["trajectory_unit_status"] == "defaulted"
    assert result["trajectory_stride"] == 1
    assert result["trajectory_stride_status"] == "defaulted"


def test_xyz_streaming_checks_fixed_topology_cells_pbc_and_step_stride(tmp_path: Path):
    trajectory = tmp_path / "positions.extxyz"
    comment = 'Lattice="10 0 0 0 10 0 0 0 10" Properties=species:S:1:pos:R:3 pbc="T T T" step='
    trajectory.write_text(
        "2\n" + comment + "0\nH 0 0 0\nO 1 0 0\n"
        + "2\n" + comment + "5\nH 0.1 0 0\nO 1.1 0 0\n",
        encoding="utf-8",
    )
    result = _scan_xyz(trajectory, kind_elements={})
    assert result["frame_count"] == 2
    assert result["atom_count"] == 2
    assert result["frame_stride_steps"] == 5
    assert result["element_counts"] == {"H": 1, "O": 1}
    assert result["embedded_pbc"] == [True, True, True]
    assert result["embedded_cell"]["dimensions_angstrom"] == pytest.approx([10, 10, 10, 90, 90, 90])


def test_xyz_streaming_rejects_atom_order_changes(tmp_path: Path):
    trajectory = tmp_path / "bad.xyz"
    trajectory.write_text(
        "2\nframe 0\nH 0 0 0\nO 1 0 0\n"
        "2\nframe 1\nO 0 0 0\nH 1 0 0\n",
        encoding="utf-8",
    )
    with pytest.raises(CP2KMetadataError, match="atom count/order changes"):
        _scan_xyz(trajectory, kind_elements={})


def test_output_parser_streams_large_log_and_reads_terminal_status(tmp_path: Path, monkeypatch):
    output = tmp_path / "large.out"
    output.write_text(
        "CP2K VERSION 2025.2\n" + (" unrelated log detail\n" * 20000)
        + CP2K_OUTPUT,
        encoding="utf-8",
    )
    original_read_text = Path.read_text

    def guarded_read_text(path, *args, **kwargs):
        if path == output:
            raise AssertionError(".out must be scanned as a stream, not loaded using read_text()")
        return original_read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", guarded_read_text)
    parsed = _scan_cp2k_output(output)
    assert parsed["run_type"] == "MD"
    assert parsed["timestep_fs"] == pytest.approx(0.5)
    assert parsed["cell_constant"] is True
    assert parsed["program_status"] == "completed"
    assert parsed["atoms"]["atom_count"] == 2
    assert parsed["atoms"]["element_order"] == ["H", "O"]
    assert parsed["atoms"]["coordinate_unit"] == "ANGSTROM"


def test_resolver_cross_validates_all_sources_and_records_explicit_wrapping(tmp_path: Path, monkeypatch):
    files = _write_fixture(tmp_path)
    descriptors = _descriptors(files)
    monkeypatch.setattr(
        md_readers,
        "read_cp2k_energy_artifact",
        lambda project_root, artifact_id: {
            "reader_version": "test-reader",
            "step": [0, 2, 4],
            "time_fs": [0.0, 1.0, 2.0],
        },
    )
    context = resolve_cp2k_md_metadata(
        tmp_path,
        descriptors,
        trajectory_artifact_id=None,
        upstream_job_reference="JOB-172158",
        operation_id="md.msd",
        coordinates_unwrapped=False,
    )

    assert context["frame_count"] == 3
    assert context["atom_count"] == 2
    assert context["cp2k_output"]["atoms"]["element_order"] == ["H", "O"]
    assert context["field_provenance"]["atom_topology"]["status"] == "cross_validated"
    assert "ART-OUTPUT" in context["field_provenance"]["atom_topology"]["sources"]
    assert context["pbc"] == [True, True, True]
    assert context["cell"]["dimensions_angstrom"] == pytest.approx([10, 10, 10, 90, 90, 90])
    assert context["md_timestep_fs"] == pytest.approx(0.5)
    assert context["trajectory_frame_stride_steps"] == 2
    assert context["trajectory_frame_interval_ps"] == pytest.approx(0.001)
    assert context["energy_time_axis"]["record_count"] == 3
    assert context["energy_time_axis"]["unique_step_differences"] == [2]
    assert context["operation_metadata"]["time_basis"]["time_step_ps"] == pytest.approx(0.001)
    assert context["operation_metadata"]["trajectory_role"] == "positions"
    assert context["coordinates_unwrapped"] is False
    assert context["operation_metadata"]["coordinates_unwrapped"] is False
    assert context["field_provenance"]["coordinates_wrapped"]["status"] == "caller_supplied"
    assert {item["artifact_id"] for item in context["sources"]} == {
        "ART-INPUT", "ART-OUTPUT", "ART-ENERGY", "ART-POSITIONS"
    }


def test_resolver_rejects_source_conflicts_and_partial_pbc(tmp_path: Path):
    files = _write_fixture(tmp_path, with_energy=False)
    conflicting = CP2K_OUTPUT.replace("10.0 0.0 0.0", "11.0 0.0 0.0", 1)
    files["output"].write_text(conflicting, encoding="utf-8")
    with pytest.raises(CP2KMetadataError) as error:
        resolve_cp2k_md_metadata(
            tmp_path, _descriptors(files), trajectory_artifact_id=None,
            upstream_job_reference="JOB-172158", operation_id="md.rdf",
        )
    assert error.value.code == "CP2K_METADATA_SOURCE_CONFLICT"

    partial_input = CP2K_INPUT.replace("PERIODIC XYZ", "PERIODIC XY")
    files["input"].write_text(partial_input, encoding="utf-8")
    # Keep the output PBC aligned with the input so the partial-periodic gate is tested.
    files["output"].write_text(CP2K_OUTPUT.replace("Periodicity: XYZ", "Periodicity: XY"), encoding="utf-8")
    with pytest.raises(CP2KMetadataError) as error:
        resolve_cp2k_md_metadata(
            tmp_path, _descriptors(files), trajectory_artifact_id=None,
            upstream_job_reference="JOB-172158", operation_id="md.rdf",
        )
    assert error.value.code == "CP2K_PARTIAL_PBC_UNSUPPORTED"


def test_npt_and_restart_only_cells_do_not_claim_constant_initial_cell(tmp_path: Path):
    variable = CP2K_INPUT.replace("ENSEMBLE NVE", "ENSEMBLE NPT_F")
    input_path = tmp_path / "variable.inp"
    input_path.write_text(variable, encoding="utf-8")
    trajectory = tmp_path / "positions.xyz"
    trajectory.write_text(POSITION_XYZ, encoding="utf-8")
    descriptors = [
        {
            "artifact_id": "ART-IN", "sha256": _sha(input_path), "format_id": "cp2k_input",
            "role": "input", "path": str(input_path), "job_reference": "JOB-1",
        },
        {
            "artifact_id": "ART-XYZ", "sha256": _sha(trajectory), "format_id": "xyz_trajectory",
            "role": "position_trajectory", "path": str(trajectory), "job_reference": "JOB-1",
        },
    ]
    with pytest.raises(CP2KMetadataError) as error:
        resolve_cp2k_md_metadata(
            tmp_path, descriptors, trajectory_artifact_id=None,
            upstream_job_reference="JOB-1", operation_id="md.rdf",
        )
    assert error.value.code == "VARIABLE_CELL_UNSUPPORTED"


def _register_job_artifact(project: Path, source: Path, *, role: str, format_id: str, job_reference: str):
    manifest = register_inputs(project, source, source_class="computational_output")
    artifact_id = manifest["artifact_ids"][0]
    record_path = project / "registry" / "artifacts" / f"{artifact_id}.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["role"] = role
    record["format_id"] = format_id
    record_path.write_text(json.dumps(record), encoding="utf-8")
    registered_path = resolve_artifact_path(project, artifact_id)
    return {
        "artifact_id": artifact_id,
        "sha256": record["sha256"],
        "format_id": format_id,
        "role": role,
        "path": str(registered_path),
        "job_reference": job_reference,
    }


def test_dispatcher_automatically_supplies_job_metadata_without_manual_duplication(tmp_path: Path, monkeypatch):
    source_root = tmp_path / "incoming"
    source_root.mkdir()
    files = _write_fixture(source_root)
    files["forces"] = source_root / "forces.xyz"
    files["forces"].write_text(POSITION_XYZ, encoding="utf-8")
    project = tmp_path / "project"
    job_ref = "JOB-172158"
    jobs = [
        _register_job_artifact(project, files["input"], role="input", format_id="cp2k_input", job_reference=job_ref),
        _register_job_artifact(project, files["output"], role="output", format_id="cp2k_output", job_reference=job_ref),
        _register_job_artifact(project, files["energy"], role="energy_trajectory", format_id="cp2k_energy_trajectory", job_reference=job_ref),
        _register_job_artifact(project, files["positions"], role="position_trajectory", format_id="xyz_trajectory", job_reference=job_ref),
        _register_job_artifact(project, files["forces"], role="force_trajectory", format_id="xyz_trajectory", job_reference=job_ref),
    ]
    trajectory = next(item for item in jobs if item["role"] == "position_trajectory")
    monkeypatch.setattr(
        md_readers,
        "read_cp2k_energy_artifact",
        lambda project_root, artifact_id: {
            "reader_version": "test-reader",
            "step": [0, 2, 4],
            "time_fs": [0.0, 1.0, 2.0],
        },
    )
    captured = {}

    def capture_run(**kwargs):
        captured.update(kwargs)
        return {"status": "captured", "parameters": dict(kwargs["parameters"])}

    monkeypatch.setattr(md_operations, "_run_operation", capture_run)
    result = md_operations.run_md_operation(
        "md.rdf",
        project_root=project,
        input_artifacts=[trajectory],
        job_artifacts=jobs,
        upstream_job_reference=job_ref,
        parameters={
            "selection_a": "name H",
            "selection_b": "name O",
            "range_angstrom": [0.1, 4.0],
            "generate_plot": False,
        },
    )

    assert result["status"] == "captured"
    assert result["parameters"]["trajectory_artifact_id"] == trajectory["artifact_id"]
    assert result["parameters"]["trajectory_role"] == "positions"
    assert result["parameters"]["topology_mode"] == "xyz_atom_labels"
    assert result["parameters"]["position_unit"] == "angstrom"
    assert result["parameters"]["pbc"] == [True, True, True]
    assert result["parameters"]["cell_dimensions_angstrom"] == pytest.approx([10, 10, 10, 90, 90, 90])
    assert captured["cp2k_md_context"]["coordinates_unwrapped"] is None
    force_id = next(item["artifact_id"] for item in jobs if item["role"] == "force_trajectory")
    assert len(captured["input_artifact_ids"]) == 4
    assert force_id not in captured["input_artifact_ids"]
    assert force_id not in {item["artifact_id"] for item in captured["cp2k_md_context"]["sources"]}


def test_dispatcher_rejects_an_artifact_from_a_different_job(tmp_path: Path, monkeypatch):
    source_root = tmp_path / "incoming"
    source_root.mkdir()
    files = _write_fixture(source_root, with_output=False, with_energy=False)
    project = tmp_path / "project"
    jobs = [
        _register_job_artifact(project, files["input"], role="input", format_id="cp2k_input", job_reference="JOB-1"),
        _register_job_artifact(project, files["positions"], role="position_trajectory", format_id="xyz_trajectory", job_reference="JOB-OTHER"),
    ]
    trajectory = jobs[-1]
    result = md_operations.run_md_operation(
        "md.rdf",
        project_root=project,
        input_artifacts=[trajectory],
        job_artifacts=jobs,
        upstream_job_reference="JOB-1",
        parameters={"selection_a": "all", "selection_b": "all", "range_angstrom": [0.1, 4.0]},
    )
    assert result["status"] == "blocked"
    assert result["blocker"]["code"] == "CP2K_JOB_ARTIFACT_CROSS_JOB"



def test_restart_checkpoint_cell_is_not_used_as_the_only_initial_cell_source(tmp_path: Path):
    input_text = CP2K_INPUT.replace(
        "    &CELL\n      ABC [angstrom] 10.0 10.0 10.0\n      PERIODIC XYZ\n    &END CELL\n",
        "",
    )
    input_path = tmp_path / "job.inp"
    input_path.write_text(input_text, encoding="utf-8")
    restart_path = tmp_path / "job.restart"
    restart_path.write_text(
        "&CELL\n ABC [angstrom] 10.0 10.0 10.0\n PERIODIC XYZ\n&END CELL\n"
        "&COORD\n H 0.0 0.0 0.0\n O 1.0 0.0 0.0\n&END COORD\n",
        encoding="utf-8",
    )
    trajectory_path = tmp_path / "positions.xyz"
    trajectory_path.write_text(POSITION_XYZ, encoding="utf-8")
    descriptors = [
        {"artifact_id": "ART-IN", "sha256": _sha(input_path), "format_id": "cp2k_input",
         "role": "input", "path": str(input_path), "job_reference": "JOB-1"},
        {"artifact_id": "ART-RST", "sha256": _sha(restart_path), "format_id": "cp2k_input",
         "role": "restart", "path": str(restart_path), "job_reference": "JOB-1"},
        {"artifact_id": "ART-XYZ", "sha256": _sha(trajectory_path), "format_id": "xyz_trajectory",
         "role": "position_trajectory", "path": str(trajectory_path), "job_reference": "JOB-1"},
    ]
    context = resolve_cp2k_md_metadata(
        tmp_path, descriptors, trajectory_artifact_id=None,
        upstream_job_reference="JOB-1", operation_id="md.rdf",
    )
    assert context["cell"] is None
    assert context["pbc"] == [True, True, True]
    assert context["field_provenance"]["cell"]["status"] == "unavailable"



def test_cell_angle_unit_and_mixed_abc_vector_declaration_is_blocked(tmp_path: Path):
    text = CP2K_INPUT.replace(
        "      ABC [angstrom] 10.0 10.0 10.0\n",
        "      ABC 10.0 10.0 10.0\n      ALPHA_BETA_GAMMA [deg] 90.0 90.0 120.0\n",
    )
    path = tmp_path / "angle.inp"
    path.write_text(text, encoding="utf-8")
    result = _parse_cp2k_text(path, source_kind="input")
    assert result["cell"]["dimensions_angstrom"] == pytest.approx([10, 10, 10, 90, 90, 120])

    ambiguous = text.replace(
        "      ALPHA_BETA_GAMMA [deg] 90.0 90.0 120.0\n",
        "      ALPHA_BETA_GAMMA [deg] 90.0 90.0 120.0\n"
        "      A [angstrom] 20.0 0.0 0.0\n",
    )
    path.write_text(ambiguous, encoding="utf-8")
    with pytest.raises(CP2KMetadataError) as error:
        _parse_cp2k_text(path, source_kind="input")
    assert error.value.code == "CP2K_CELL_SPECIFICATION_AMBIGUOUS"

def test_cell_file_name_precedence_is_a_typed_blocker(tmp_path: Path):
    text = CP2K_INPUT.replace(
        "      ABC [angstrom] 10.0 10.0 10.0\n",
        "      ABC [angstrom] 10.0 10.0 10.0\n      CELL_FILE_NAME \"external.cell\"\n",
    )
    input_path = tmp_path / "job.inp"
    input_path.write_text(text, encoding="utf-8")
    trajectory_path = tmp_path / "positions.xyz"
    trajectory_path.write_text(POSITION_XYZ, encoding="utf-8")
    descriptors = [
        {"artifact_id": "ART-IN", "sha256": _sha(input_path), "format_id": "cp2k_input",
         "role": "input", "path": str(input_path), "job_reference": "JOB-1"},
        {"artifact_id": "ART-XYZ", "sha256": _sha(trajectory_path), "format_id": "xyz_trajectory",
         "role": "position_trajectory", "path": str(trajectory_path), "job_reference": "JOB-1"},
    ]
    with pytest.raises(CP2KMetadataError) as error:
        resolve_cp2k_md_metadata(
            tmp_path, descriptors, trajectory_artifact_id=None,
            upstream_job_reference="JOB-1", operation_id="md.rdf",
        )
    assert error.value.code == "CP2K_EXTERNAL_CELL_UNRESOLVED"


def test_rdf_does_not_require_consistent_energy_or_md_time_axis(tmp_path: Path, monkeypatch):
    files = _write_fixture(tmp_path)
    monkeypatch.setattr(
        md_readers,
        "read_cp2k_energy_artifact",
        lambda project_root, artifact_id: {
            "reader_version": "test-reader",
            "step": [0, 2, 4],
            "time_fs": [0.0, 1.5, 3.0],
        },
    )
    context = resolve_cp2k_md_metadata(
        tmp_path, _descriptors(files), trajectory_artifact_id=None,
        upstream_job_reference="JOB-172158", operation_id="md.rdf",
    )
    assert context["md_timestep_fs"] == pytest.approx(0.5)
    assert context["energy_time_axis"]["time_per_md_step_fs"] == pytest.approx(0.75)
    assert context["warnings"]
    assert "time_basis" not in context["operation_metadata"]


def test_msd_blocks_when_energy_time_axis_conflicts_with_cp2k_timestep(tmp_path: Path, monkeypatch):
    files = _write_fixture(tmp_path)
    monkeypatch.setattr(
        md_readers,
        "read_cp2k_energy_artifact",
        lambda project_root, artifact_id: {
            "reader_version": "test-reader",
            "step": [0, 2, 4],
            "time_fs": [0.0, 1.5, 3.0],
        },
    )
    with pytest.raises(CP2KMetadataError) as error:
        resolve_cp2k_md_metadata(
            tmp_path, _descriptors(files), trajectory_artifact_id=None,
            upstream_job_reference="JOB-172158", operation_id="md.msd",
        )
    assert error.value.code == "CP2K_ENERGY_TIMESTEP_CONFLICT"



def test_cp2k_input_reader_supports_explicit_a_b_c_cell_vectors(tmp_path: Path):
    text = CP2K_INPUT.replace(
        "      ABC [angstrom] 10.0 10.0 10.0\n",
        "      A [angstrom] 10.0 0.0 0.0\n"
        "      B [angstrom] 0.0 10.0 0.0\n"
        "      C [angstrom] 0.0 0.0 10.0\n",
    )
    path = tmp_path / "vectors.inp"
    path.write_text(text, encoding="utf-8")
    result = _parse_cp2k_text(path, source_kind="input")
    assert result["cell"]["dimensions_angstrom"] == pytest.approx([10, 10, 10, 90, 90, 90])


def test_force_xyz_cannot_be_selected_for_rdf_or_msd(tmp_path: Path):
    files = _write_fixture(tmp_path, with_output=False, with_energy=False)
    descriptors = _descriptors(files)
    position = next(item for item in descriptors if item["role"] == "position_trajectory")
    position["role"] = "force_trajectory"
    with pytest.raises(CP2KMetadataError) as error:
        resolve_cp2k_md_metadata(
            tmp_path, descriptors, trajectory_artifact_id=position["artifact_id"],
            upstream_job_reference="JOB-172158", operation_id="md.rdf",
        )
    assert error.value.code == "CP2K_FORCE_TRAJECTORY_NOT_POSITION"


def test_resolver_rejects_output_atom_order_conflicting_with_position_xyz(tmp_path: Path):
    files = _write_fixture(tmp_path, with_energy=False)
    files["output"].write_text(
        CP2K_OUTPUT.replace(
            "      1    1 H     1", "      1    1 O     8"
        ).replace(
            "      2    2 O     8", "      2    2 H     1"
        ),
        encoding="utf-8",
    )
    with pytest.raises(CP2KMetadataError) as error:
        resolve_cp2k_md_metadata(
            tmp_path, _descriptors(files), trajectory_artifact_id=None,
            upstream_job_reference="JOB-172158", operation_id="md.rdf",
        )
    assert error.value.code == "CP2K_OUTPUT_TOPOLOGY_CONFLICT"


def test_msd_resolver_requires_explicit_coordinate_wrapping(tmp_path: Path, monkeypatch):
    files = _write_fixture(tmp_path)
    monkeypatch.setattr(
        md_readers,
        "read_cp2k_energy_artifact",
        lambda project_root, artifact_id: {
            "reader_version": "test-reader",
            "step": [0, 2, 4],
            "time_fs": [0.0, 1.0, 2.0],
        },
    )
    with pytest.raises(CP2KMetadataError) as error:
        resolve_cp2k_md_metadata(
            tmp_path, _descriptors(files), trajectory_artifact_id=None,
            upstream_job_reference="JOB-172158", operation_id="md.msd",
        )
    assert error.value.code == "CP2K_COORDINATE_WRAPPING_UNSPECIFIED"


def test_rdf_ignores_nonuniform_xyz_step_axis_but_msd_blocks_it(tmp_path: Path, monkeypatch):
    files = _write_fixture(tmp_path, with_energy=False)
    files["positions"].write_text(
        "2\ni = 0\nH 0 0 0\nO 1 0 0\n"
        "2\ni = 2\nH 0.1 0 0\nO 1.1 0 0\n"
        "2\ni = 5\nH 0.2 0 0\nO 1.2 0 0\n",
        encoding="utf-8",
    )
    descriptors = _descriptors(files)
    rdf = resolve_cp2k_md_metadata(
        tmp_path, descriptors, trajectory_artifact_id=None,
        upstream_job_reference="JOB-172158", operation_id="md.rdf",
    )
    assert rdf["field_provenance"]["trajectory_frame_stride_steps"]["status"] == "conflict"
    with pytest.raises(CP2KMetadataError) as error:
        resolve_cp2k_md_metadata(
            tmp_path, descriptors, trajectory_artifact_id=None,
            upstream_job_reference="JOB-172158", operation_id="md.msd",
            coordinates_unwrapped=False,
        )
    assert error.value.code == "CP2K_XYZ_STEP_SEQUENCE_INVALID"


def test_rdf_does_not_divide_by_zero_for_invalid_energy_step_sequence(tmp_path: Path, monkeypatch):
    files = _write_fixture(tmp_path)
    monkeypatch.setattr(
        md_readers,
        "read_cp2k_energy_artifact",
        lambda project_root, artifact_id: {
            "reader_version": "test-reader",
            "step": [0, 2, 2],
            "time_fs": [0.0, 1.0, 2.0],
        },
    )
    context = resolve_cp2k_md_metadata(
        tmp_path, _descriptors(files), trajectory_artifact_id=None,
        upstream_job_reference="JOB-172158", operation_id="md.rdf",
    )
    assert context["energy_time_axis"]["time_per_md_step_fs"] is None
    assert any("non-increasing .ener" in item for item in context["warnings"])


def test_dispatcher_rejects_caller_metadata_that_conflicts_with_cp2k_sources(tmp_path: Path, monkeypatch):
    source_root = tmp_path / "incoming"
    source_root.mkdir()
    files = _write_fixture(source_root, with_output=False, with_energy=False)
    project = tmp_path / "project"
    job_ref = "JOB-METADATA-CONFLICT"
    jobs = [
        _register_job_artifact(project, files["input"], role="input", format_id="cp2k_input", job_reference=job_ref),
        _register_job_artifact(project, files["positions"], role="position_trajectory", format_id="xyz_trajectory", job_reference=job_ref),
    ]
    position = jobs[-1]
    result = md_operations.run_md_operation(
        "md.rdf",
        project_root=project,
        input_artifacts=[position],
        job_artifacts=jobs,
        upstream_job_reference=job_ref,
        parameters={"selection_a": "all", "selection_b": "all", "range_angstrom": [0.1, 4.0]},
        metadata={"pbc": [False, True, True]},
    )
    assert result["status"] == "blocked"
    assert result["blocker"]["code"] == "METADATA_PARAMETER_CONFLICT"
    assert result["blocker"]["details"]["field"] == "pbc"
    assert result["blocker"]["details"]["operation_parameter_value"] == [True, True, True]
    assert result["blocker"]["details"]["source_metadata_value"] == [False, True, True]


def test_job_resolved_elements_are_registered_for_mdanalysis_element_selection(monkeypatch, tmp_path: Path):
    class FakeAtoms:
        n_atoms = 2

        @property
        def elements(self):
            raise AttributeError("XYZ reader did not provide elements")

    class FakeUniverse:
        def __init__(self):
            self.atoms = FakeAtoms()
            self.added = {}

        def add_TopologyAttr(self, name, values):
            self.added[name] = list(values)

    universe = FakeUniverse()

    class FakeMDAnalysis:
        @staticmethod
        def Universe(*args, **kwargs):
            return universe

    result = md_operations._universe(
        FakeMDAnalysis,
        tmp_path / "positions.xyz",
        None,
        "xyz_atom_labels",
        0.001,
        element_order=["H", "O"],
    )
    assert result is universe
    assert universe.added["elements"] == ["H", "O"]


def test_job_resolved_element_order_must_match_mdanalysis_atom_count(tmp_path: Path):
    class FakeAtoms:
        n_atoms = 3

        @property
        def elements(self):
            raise AttributeError("XYZ reader did not provide elements")

    class FakeUniverse:
        atoms = FakeAtoms()

    class FakeMDAnalysis:
        @staticmethod
        def Universe(*args, **kwargs):
            return FakeUniverse()

    with pytest.raises(md_operations.MDBlocker) as error:
        md_operations._universe(
            FakeMDAnalysis,
            tmp_path / "positions.xyz",
            None,
            "xyz_atom_labels",
            0.001,
            element_order=["H", "O"],
        )
    assert error.value.code == "ELEMENT_TOPOLOGY_MISMATCH"


def test_cp2k_kind_aliases_map_to_elements_for_topology(tmp_path: Path):
    path = tmp_path / "kind_aliases.xyz"
    path.write_text(
        "2\nframe 0\nH1 0 0 0\nO2 1 0 0\n"
        "2\nframe 1\nH1 0.1 0 0\nO2 1.1 0 0\n",
        encoding="utf-8",
    )
    result = _scan_xyz(path, kind_elements={"H1": "H", "O2": "O"})
    assert result["labels"] == ["H1", "O2"]
    assert result["elements"] == ["H", "O"]
    assert result["element_counts"] == {"H": 1, "O": 1}
