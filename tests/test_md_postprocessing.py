from __future__ import annotations

import json
import types
from pathlib import Path

import pytest

from data_analysis import md_operations, md_readers
from data_analysis.inventory import detect_format
from data_analysis.register import register_inputs


XYZ = """2
i = 0, time = 0.0
H 0.0 0.0 0.0
O 1.0 0.0 0.0
2
i = 1, time = 1.0
H 0.1 0.0 0.0
O 1.1 0.0 0.0
2
i = 2, time = 2.0
H 0.2 0.0 0.0
O 1.2 0.0 0.0
2
i = 3, time = 3.0
H 0.3 0.0 0.0
O 1.3 0.0 0.0
2
i = 4, time = 4.0
H 0.4 0.0 0.0
O 1.4 0.0 0.0
"""

ENER = """# Step Nr. Time[fs] Kin.[a.u.] Temp[K] Pot.[a.u.] Cons Qty[a.u.]
0 0.0 0.001 300.0 -10.0 -9.999
1 1.0 0.001 301.0 -10.1 -10.099
"""


def _project(tmp_path: Path, filename: str = "sample-pos-1.xyz", content: str = XYZ):
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = incoming / filename
    source.write_text(content, encoding="utf-8")
    manifest = register_inputs(project, source, source_class="computational_output")
    return project, manifest["artifact_ids"][0]


def _parameters(artifact_id: str) -> dict:
    return {
        "trajectory_artifact_id": artifact_id,
        "trajectory_role": "positions",
        "topology_mode": "xyz_atom_labels",
        "position_unit": "angstrom",
        "cell_mode": "constant",
        "cell_dimensions_angstrom": [10, 10, 10, 90, 90, 90],
        "pbc": [True, True, True],
        "generate_plot": False,
    }


class _Indices(list):
    def tobytes(self):
        return ",".join(str(value) for value in self).encode("ascii")


class _Group:
    def __init__(self, indices=(0, 1)):
        self.indices = _Indices(indices)

    def __len__(self):
        return len(self.indices)


class _Trajectory:
    def __init__(self, n_frames=5):
        self.n_frames = n_frames
        self.transformations = []

    def __len__(self):
        return self.n_frames

    def add_transformations(self, *items):
        self.transformations.extend(items)


class _Universe:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.atoms = _Group((0, 1))
        self.trajectory = _Trajectory()

    def select_atoms(self, selection):
        if selection == "empty":
            return _Group(())
        if selection == "overlap-a":
            return _Group((0, 1))
        if selection == "overlap-b":
            return _Group((1, 2))
        return _Group((0, 1))


class _FakeMDA:
    Universe = _Universe


class _FakeRDF:
    def __init__(self, group_a, group_b, **kwargs):
        self.group_a, self.group_b, self.kwargs = group_a, group_b, kwargs
        self.results = types.SimpleNamespace(bins=[1.0, 2.0, 3.0], rdf=[0.2, 0.8, 1.1])

    def run(self, **kwargs):
        self.run_kwargs = kwargs
        return self


class _FakeMSD:
    def __init__(self, universe, **kwargs):
        self.universe, self.kwargs = universe, kwargs
        self.results = types.SimpleNamespace(timeseries=[0.0, 0.1, 0.4, 0.9, 1.6])

    def run(self, **kwargs):
        self.run_kwargs = kwargs
        return self


class _NoJump:
    pass


def _fake_mdanalysis():
    return _FakeMDA, _FakeRDF, _FakeMSD, _NoJump


def test_content_detection_distinguishes_cp2k_ener_and_multiframe_xyz(tmp_path: Path):
    ener = tmp_path / "trajectory.dat"
    ener.write_text(ENER, encoding="utf-8")
    xyz = tmp_path / "positions.xyz"
    xyz.write_text(XYZ, encoding="utf-8")
    single = tmp_path / "single.xyz"
    single.write_text("1\none frame\nH 0 0 0\n", encoding="utf-8")

    assert detect_format(ener)["format_id"] == "cp2k_energy_trajectory"
    try:
        from ase.io import iread as _ase_iread  # noqa: F401
    except ImportError:
        assert detect_format(xyz)["format_id"] == "xyz"
    else:
        assert detect_format(xyz)["format_id"] == "xyz_trajectory"
    assert detect_format(single)["format_id"] == "xyz"
    assert detect_format(single)["confidence"] != "content_signature"


def test_energy_reader_uses_pinned_chem_scitoolkit_api_and_records_distinct_energy_fields(
    tmp_path: Path, monkeypatch
):
    project, artifact_id = _project(tmp_path, "sample.ener", ENER)

    class StructuredEnergyTable:
        columns = [
            "step",
            "time_fs",
            "kinetic_energy_au",
            "temperature_k",
            "potential_energy_au",
            "conserved_quantity_au",
            "used_time_s",
        ]

        values = {
            "step": [0, 1],
            "time_fs": [0.0, 1.0],
            "kinetic_energy_au": [0.001, 0.002],
            "temperature_k": [300.0, 301.0],
            "potential_energy_au": [-10.0, -10.1],
            "conserved_quantity_au": [-9.8, -9.7],
            "used_time_s": [0.01, 0.02],
        }

        def __getitem__(self, name):
            return self.values[name]

    monkeypatch.setattr(
        md_readers,
        "_installed_chem_scitoolkit_source_sha",
        lambda: md_readers.CHEM_SCI_TOOLKIT_SOURCE_SHA,
    )
    monkeypatch.setattr(
        md_readers,
        "_load_cp2k_energy_reader",
        lambda: (lambda path: StructuredEnergyTable()),
    )
    result = md_readers.read_cp2k_energy_artifact(project, artifact_id)

    assert result["status"] == "parsed"
    assert result["reader_id"] == "chem-scitoolkit-cp2k-energy"
    assert result["reader_api"] == "my_sci_toolkit.simulation.cp2k.read_cp2k_energy_file"
    assert result["reader_source_sha"] == md_readers.CHEM_SCI_TOOLKIT_SOURCE_SHA
    assert result["potential_energy_hartree"] == [-10.0, -10.1]
    assert result["conserved_quantity_hartree"] == [-9.8, -9.7]
    assert result["potential_energy_hartree"] != result["conserved_quantity_hartree"]
    assert result["units"]["potential_energy_hartree"] == "hartree"
    assert result["units"]["conserved_quantity_hartree"] == "hartree"
    assert not any("total_energy" in key.lower() for key in result)
    assert not any("total_energy" in key.lower() for key in result["units"])
    assert result["n_records"] == 2


def test_energy_reader_has_a_hard_memory_boundary(tmp_path: Path):
    project, artifact_id = _project(tmp_path, "sample.ener", ENER)
    with pytest.raises(ValueError, match="RESOURCE_LIMIT"):
        md_readers.read_cp2k_energy_artifact(project, artifact_id, max_file_bytes=4)


def test_xyz_force_reader_streams_frames_and_requires_role_and_units(tmp_path: Path, monkeypatch):
    source = tmp_path / "sample-frc-1.xyz"
    source.write_text(XYZ, encoding="utf-8")

    class _Matrix(list):
        shape = (2, 3)

        def tolist(self):
            return list(self)

    class FakeAtoms:
        arrays = {"forces": _Matrix([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]])}

        def get_chemical_symbols(self):
            return ["H", "O"]

        def get_positions(self):
            return _Matrix([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]])

    monkeypatch.setattr(md_readers, "_load_ase_iread", lambda: (lambda *a, **k: iter([FakeAtoms(), FakeAtoms()])))
    frames = list(md_readers.iter_cp2k_xyz_frames(
        source, trajectory_role="forces", value_unit="eV/angstrom"
    ))

    assert len(frames) == 2
    assert frames[0]["value_source"] == "extxyz_forces_property"
    assert frames[0]["forces"][1] == [4.0, 5.0, 6.0]
    with pytest.raises(ValueError, match="trajectory_role"):
        list(md_readers.iter_cp2k_xyz_frames(source, trajectory_role="", value_unit="angstrom"))


def test_missing_topology_units_or_cell_returns_typed_blocker(tmp_path: Path):
    project, artifact_id = _project(tmp_path)

    params = _parameters(artifact_id)
    params.pop("topology_mode")
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["status"] == "blocked"
    assert result["blocker"]["code"] == "TOPOLOGY_REQUIRED"

    params = _parameters(artifact_id)
    params.pop("position_unit")
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["blocker"]["code"] == "UNITS_REQUIRED"

    params = _parameters(artifact_id)
    params.pop("cell_dimensions_angstrom")
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["blocker"]["code"] == "CELL_METADATA_REQUIRED"

    params = _parameters(artifact_id)
    params["pbc"] = [True, True, False]
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["blocker"]["code"] == "UNSUPPORTED_PBC"


def test_reader_unavailable_is_a_typed_blocker(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    monkeypatch.setattr(md_operations, "_validate_xyz_atom_mapping", lambda path, cell, pbc: 5)
    monkeypatch.setattr(
        md_operations,
        "_load_mdanalysis",
        lambda: (_ for _ in ()).throw(md_operations.MDBlocker("OPTIONAL_TOOL_UNAVAILABLE", "MDAnalysis missing")),
    )
    params = _parameters(artifact_id)
    params.update({"selection_a": "index 0", "selection_b": "index 1", "range_angstrom": [0.1, 4.0]})
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["status"] == "tool_unavailable"
    assert result["blocker"]["code"] == "OPTIONAL_TOOL_UNAVAILABLE"


def test_corrupt_artifact_sha_is_blocked_before_analysis(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    record = json.loads((project / "registry" / "artifacts" / f"{artifact_id}.json").read_text(encoding="utf-8"))
    stored = project / record["stored_relative_path"]
    stored.write_text(stored.read_text(encoding="utf-8") + "# tampered\n", encoding="utf-8")
    monkeypatch.setattr(md_operations, "_load_mdanalysis", _fake_mdanalysis)
    params = _parameters(artifact_id)
    params.update({"selection_a": "index 0", "selection_b": "index 1", "range_angstrom": [0.1, 4.0]})
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["blocker"]["code"] == "ARTIFACT_INTEGRITY_FAILURE"


def test_rdf_operation_registers_outputs_and_analysis_run_lineage(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    monkeypatch.setattr(md_operations, "_validate_xyz_atom_mapping", lambda path, cell, pbc: 5)
    monkeypatch.setattr(md_operations, "_load_mdanalysis", _fake_mdanalysis)
    params = _parameters(artifact_id)
    params.update({
        "selection_a": "index 0",
        "selection_b": "index 1",
        "range_angstrom": [0.1, 4.0],
        "nbins": 3,
    })
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )

    assert result["status"] == "completed"
    assert result["result"]["result_type"] == "radial_distribution_function"
    assert len(result["output_artifacts"]) == 1
    derived_id = result["output_artifacts"][0]["artifact_id"]
    artifact_record = json.loads(
        (project / "registry" / "artifacts" / f"{derived_id}.json").read_text(encoding="utf-8")
    )
    assert artifact_record["parent_artifact_ids"] == [artifact_id]
    run = result["analysis_run"]
    assert run["input_artifact_ids"] == [artifact_id]
    assert derived_id in run["output_artifact_ids"]
    assert run["output_hashes"][derived_id] == result["output_artifacts"][0]["sha256"]
    assert run["md_provenance"]["source_artifacts"][0]["sha256"]
    assert Path(result["analysis_run_record_path"]).is_file()


def test_msd_delegates_curve_to_mdanalysis_and_diffusion_fit_to_toolkit(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    monkeypatch.setattr(md_operations, "_validate_xyz_atom_mapping", lambda path, cell, pbc: 5)
    monkeypatch.setattr(md_operations, "_load_mdanalysis", _fake_mdanalysis)
    monkeypatch.setattr(md_operations, "_load_diffusion_fitter", lambda capabilities: (
        lambda time_ps, msd, dim, fit_range_fraction: (1.5, 0.98)
    ))
    params = _parameters(artifact_id)
    params.update({
        "selection": "index 0 1",
        "msd_type": "xyz",
        "time_step_ps": 0.5,
        "coordinates_unwrapped": True,
    })
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.msd",
        input_artifact_ids=[artifact_id], parameters=params,
    )

    assert result["status"] == "completed"
    assert result["result"]["time_ps"] == [0.0, 0.5, 1.0, 1.5, 2.0]
    assert result["result"]["diffusion_coefficient_1e_minus9_m2_s"] == 1.5
    assert result["analysis_run"]["md_provenance"]["diffusion_fit_library"]["source_sha"] == md_readers.CHEM_SCI_TOOLKIT_SOURCE_SHA


def test_msd_requires_time_basis_and_wrapping_declaration(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    params = _parameters(artifact_id)
    params.update({"selection": "index 0", "msd_type": "xyz", "coordinates_unwrapped": True})
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.msd",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["blocker"]["code"] == "TIME_BASIS_REQUIRED"

    monkeypatch.setattr(md_operations, "_validate_xyz_atom_mapping", lambda path, cell, pbc: 5)
    monkeypatch.setattr(md_operations, "_load_mdanalysis", _fake_mdanalysis)
    params["time_step_ps"] = 0.5
    params.pop("coordinates_unwrapped")
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.msd",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["blocker"]["code"] == "COORDINATE_WRAPPING_UNSPECIFIED"


def test_md_operation_requires_explicit_position_trajectory_role(tmp_path: Path):
    project, artifact_id = _project(tmp_path)
    params = _parameters(artifact_id)
    params.pop("trajectory_role")
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["blocker"]["code"] == "TRAJECTORY_ROLE_REQUIRED"

    params["trajectory_role"] = "forces"
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["blocker"]["code"] == "UNSUPPORTED_TRAJECTORY_ROLE"


def test_embedded_xyz_pbc_must_match_user_declaration(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    monkeypatch.setattr(
        md_operations,
        "_validate_xyz_atom_mapping",
        lambda path, cell, pbc: (_ for _ in ()).throw(
            md_operations.MDBlocker("PBC_METADATA_MISMATCH", "embedded PBC differs")
        ),
    )
    params = _parameters(artifact_id)
    params.update({"selection_a": "index 0", "selection_b": "index 1", "range_angstrom": [0.1, 4.0]})
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["status"] == "blocked"
    assert result["blocker"]["code"] == "PBC_METADATA_MISMATCH"


def test_separate_topology_requires_explicit_identity_mapping(tmp_path: Path):
    project, artifact_id = _project(tmp_path)
    params = _parameters(artifact_id)
    params.update({"topology_mode": "separate_artifact", "topology_artifact_id": artifact_id})
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["blocker"]["code"] == "ATOM_MAPPING_REQUIRED"


def test_cell_and_pbc_helper_preserves_explicit_flags():
    pbc = [True, True, True]
    assert all(type(value) is bool for value in pbc)
    with pytest.raises(md_operations.MDBlocker):
        md_operations._cell({
            "cell_mode": "constant",
            "cell_dimensions_angstrom": [10, 10, 10, 90, 90, 90],
            "pbc": [1, 1, 1],
        })


def test_ase_xyz_reader_emits_embedded_cell_and_pbc(tmp_path: Path, monkeypatch):
    source = tmp_path / "sample-extxyz.xyz"
    source.write_text(XYZ, encoding="utf-8")

    class _Matrix(list):
        shape = (2, 3)

        def tolist(self):
            return list(self)

    class _Cell:
        array = _Matrix([[10.0, 0.0, 0.0], [0.0, 10.0, 0.0], [0.0, 0.0, 10.0]])

    class FakeAtoms:
        arrays = {}

        def __init__(self):
            self.cell = _Cell()

        def get_chemical_symbols(self):
            return ["H", "O"]

        def get_positions(self):
            return _Matrix([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]])

        def get_pbc(self):
            return [True, True, True]

    monkeypatch.setattr(
        md_readers, "_load_ase_iread",
        lambda: (lambda *args, **kwargs: iter([FakeAtoms(), FakeAtoms()])),
    )
    frames = list(md_readers.iter_cp2k_xyz_frames(
        source, trajectory_role="positions", value_unit="angstrom"
    ))
    assert frames[0]["cell_dimensions_angstrom"] == [10.0, 10.0, 10.0, 90.0, 90.0, 90.0]
    assert frames[0]["pbc"] == [True, True, True]


def test_xyz_preflight_blocks_embedded_pbc_mismatch(tmp_path: Path, monkeypatch):
    path = tmp_path / "dummy.xyz"
    path.write_text(XYZ, encoding="utf-8")
    frames = [
        {"cell_dimensions_angstrom": [10, 10, 10, 90, 90, 90], "pbc": [False, True, True]},
        {"cell_dimensions_angstrom": [10, 10, 10, 90, 90, 90], "pbc": [False, True, True]},
    ]
    monkeypatch.setattr(
        md_readers, "iter_cp2k_xyz_frames",
        lambda *args, **kwargs: iter(frames),
    )
    with pytest.raises(md_operations.MDBlocker) as error:
        md_operations._validate_xyz_atom_mapping(
            path, [10, 10, 10, 90, 90, 90], [True, True, True]
        )
    assert error.value.code == "PBC_METADATA_MISMATCH"


def test_md_reader_discovery_uses_the_shared_reader_registry():
    readers = md_readers.list_md_readers()
    by_id = {entry["reader_id"]: entry for entry in readers}
    assert {"chem-scitoolkit-cp2k-energy", "ase-xyz", "MDAnalysis-xyz"} <= set(by_id)
    assert by_id["chem-scitoolkit-cp2k-energy"]["source_sha"] == md_readers.CHEM_SCI_TOOLKIT_SOURCE_SHA
    assert "capabilities" in by_id["ase-xyz"]
    assert "limits" in by_id["MDAnalysis-xyz"]


def test_missing_pbc_is_blocked_not_defaulted(tmp_path: Path):
    project, artifact_id = _project(tmp_path)
    params = _parameters(artifact_id)
    params.pop("pbc")
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["status"] == "blocked"
    assert result["blocker"]["code"] == "UNSUPPORTED_PBC"


def test_rdf_blocks_partially_overlapping_selections(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    monkeypatch.setattr(md_operations, "_validate_xyz_atom_mapping", lambda path, cell, pbc: 5)
    monkeypatch.setattr(md_operations, "_load_mdanalysis", _fake_mdanalysis)
    params = _parameters(artifact_id)
    params.update({
        "selection_a": "overlap-a",
        "selection_b": "overlap-b",
        "range_angstrom": [0.1, 4.0],
        "nbins": 3,
    })
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["status"] == "blocked"
    assert result["blocker"]["code"] == "OVERLAPPING_RDF_SELECTIONS_UNSUPPORTED"


def test_rdf_records_self_pair_exclusion_for_identical_selections(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    monkeypatch.setattr(md_operations, "_validate_xyz_atom_mapping", lambda path, cell, pbc: 5)
    monkeypatch.setattr(md_operations, "_load_mdanalysis", _fake_mdanalysis)
    params = _parameters(artifact_id)
    params.update({
        "selection_a": "same",
        "selection_b": "same",
        "range_angstrom": [0.1, 4.0],
        "nbins": 3,
    })
    result = md_operations.run_md_operation(
        project_root=project, operation_id="md.rdf",
        input_artifact_ids=[artifact_id], parameters=params,
    )
    assert result["status"] == "completed"
    assert result["result"]["self_pair_policy"] == "exclude_identical_index_pairs"
