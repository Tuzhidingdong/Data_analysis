from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from data_analysis.artifact_store import register_derived_artifact
from data_analysis.chem_scitoolkit_operations import (
    attach_cube_slice_source_data,
    attach_scf_source_data,
    run_chem_scitoolkit_operation,
)
from data_analysis.dft_operations import list_dft_operations, run_dft_operation
from data_analysis.figure_source_data import write_source_data_csv
from data_analysis.register import register_inputs


STATE_PDOS = """# Projected DOS for atomic kind H at iteration step i = 1
# E(Fermi) = 0.100000 a.u. = 2.721139 eV
#          MO Energy[a.u.]      Occupation      Total       s  p  d  f
       1  -0.500000        2.000000  1.00000000  0.70000000  0.2  0.1  0.0
       2   0.200000        0.000000  0.50000000  0.10000000  0.2  0.1  0.1
"""


def _source_artifact(project: Path, incoming: Path) -> str:
    incoming.mkdir(parents=True, exist_ok=True)
    (incoming / "source.txt").write_text("registered source\n", encoding="utf-8")
    return register_inputs(project, incoming, source_class="computational_output")["artifact_ids"][0]


def _csv_rows(path: Path):
    with path.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames, list(reader)


def test_source_data_csv_round_trips_exact_plot_arrays_and_registers_hash(tmp_path: Path):
    project = tmp_path / "project"
    source_id = _source_artifact(project, tmp_path / "incoming")
    target = project / "data" / "derived" / "figures" / "curve_source_data.csv"
    x = [0.12345678901234566, -10.0, 5.0]
    y = [1.2345678901234567, -0.0, 9.876543210987654]
    descriptor = write_source_data_csv(
        project,
        target,
        columns={"Energy_minus_EF_eV": x, "s_projection": y},
        units={"Energy_minus_EF_eV": "eV", "s_projection": "states/eV"},
        source_artifact_ids=[source_id],
        operation_id="dft.pdos.plot",
        provenance={"plot_arrays": "exact"},
    )
    headers, rows = _csv_rows(target)
    assert headers == ["Energy_minus_EF_eV [eV]", "s_projection [states/eV]"]
    assert [float(row[headers[0]]) for row in rows] == x
    assert [float(row[headers[1]]) for row in rows] == y
    assert descriptor["sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()
    record = json.loads(
        (project / "registry" / "artifacts" / f"{descriptor['artifact_id']}.json").read_text(encoding="utf-8")
    )
    assert record["sha256"] == descriptor["sha256"]
    assert record["parent_artifact_ids"] == [source_id]
    assert record["provenance"]["source_data_contract"] == "plot_input_arrays_v1"


def test_source_data_rejects_non_finite_arrays(tmp_path: Path):
    project = tmp_path / "project"
    source_id = _source_artifact(project, tmp_path / "incoming")
    with pytest.raises(ValueError, match="NaN or infinite"):
        write_source_data_csv(
            project,
            project / "data" / "derived" / "bad_source_data.csv",
            columns={"x": [0.0, float("nan")]},
            units={"x": "eV"},
            source_artifact_ids=[source_id],
            operation_id="test.plot",
        )


def test_all_requested_chem_scitoolkit_operations_are_registered():
    operation_ids = {item["operation_id"] for item in list_dft_operations()}
    expected = {
        "dft.charge.hirshfeld", "dft.charge.bader", "dft.cube.diff",
        "dft.vacuum.reference", "md.cp2k.ener", "md.cp2k.colvar",
        "md.diffusion.fit", "dft.vibrations.ase", "dft.thermochemistry.harmonic",
        "dft.multiwfn.esp", "dft.multiwfn.elf", "dft.multiwfn.cohp",
        "dft.multiwfn.ldos", "viz.panel.collage",
    }
    assert expected.issubset(operation_ids)


def test_toolkit_source_unverified_returns_explicit_unavailable(tmp_path: Path, monkeypatch):
    import data_analysis.md_readers as md_readers

    monkeypatch.setattr(
        md_readers,
        "md_reader_capabilities",
        lambda: {
            "chem_scitoolkit_source_verified": False,
            "chem_scitoolkit_source_sha": None,
        },
    )
    result = run_chem_scitoolkit_operation(
        "dft.charge.hirshfeld", project_root=tmp_path
    )
    assert result["status"] == "unavailable"
    assert result["outputs"] == []
    assert "verified" in result["unavailable"]["message"].lower()


def test_scf_source_data_contains_exact_energy_and_delta_series(tmp_path: Path):
    project = tmp_path / "project"
    source_id = _source_artifact(project, tmp_path / "incoming")
    output_dir = project / "data" / "derived" / "scf"
    output_dir.mkdir(parents=True)
    records_path = output_dir / "scf_records.json"
    records_path.write_text(
        json.dumps({
            "scf_segments": [{
                "segment_id": "SCF-1",
                "iterations": [
                    {"iteration": 1, "source_line_number": 11, "total_energy": -1.2345678901234567, "energy_change": None},
                    {"iteration": 2, "source_line_number": 12, "total_energy": -1.3456789012345678, "energy_change": -0.1111110111111111},
                    {"iteration": 3, "source_line_number": 13, "total_energy": -1.4567890123456789, "energy_change": -0.1111101111111111},
                ],
            }],
            "plots": [{
                "energy_unit": "hartree",
                "relative_path": "data/derived/scf/scf_convergence_hartree.png",
                "segments": [{"segment_id": "SCF-1", "series_index": 0, "source_line_numbers": [11, 12, 13]}],
            }],
        }),
        encoding="utf-8",
    )
    records_descriptor = register_derived_artifact(
        project, records_path, source_artifact_ids=[source_id],
        format_id="json_records", parse_status="parsed",
        parse_assurance="structurally_validated",
    )
    result = attach_scf_source_data(
        project,
        {"source_artifact_id": source_id, "derived_artifacts": [records_descriptor]},
    )
    summary = result["source_data_artifacts"][0]
    path = project / summary["path"]
    headers, rows = _csv_rows(path)
    assert headers == [
        "segment_id [identifier]", "series_index [1]", "source_line_number [1]",
        "scf_step [1]", "total_energy_ha [Ha]", "delta_scf_step [1]", "delta_energy_ha [Ha]",
    ]
    assert [int(row[headers[2]]) for row in rows] == [11, 12, 13]
    assert [int(row[headers[3]]) for row in rows] == [1, 2, 3]
    assert [float(row[headers[4]]) for row in rows] == [
        -1.2345678901234567, -1.3456789012345678, -1.4567890123456789
    ]
    assert rows[0][headers[5]] == ""
    assert [int(row[headers[5]]) for row in rows[1:]] == [2, 3]
    assert [float(row[headers[6]]) for row in rows[1:]] == [
        -0.1111110111111111, -0.1111101111111111
    ]
    assert result["evidence"]["source_data_sha256"] == summary["sha256"]
    assert result["evidence"]["source_data_artifact_id"] == summary["artifact_id"]
    assert result["evidence"]["source_data_sha256"] == summary["sha256"]
    assert result["evidence"]["source_data_artifact_links"] == [{
        "figure_path": "data/derived/scf/scf_convergence_hartree.png",
        "source_data_artifact_id": summary["artifact_id"],
        "source_data_sha256": summary["sha256"],
        "source_data_path": summary["path"],
    }]


def test_cube_slice_source_data_matches_meshgrid_coordinates_and_scalar_plane(tmp_path: Path):
    project = tmp_path / "project"
    source_id = _source_artifact(project, tmp_path / "incoming")
    volume = np.arange(8, dtype=float).reshape((2, 2, 2))
    output_dir = project / "data" / "derived" / "cube"
    output_dir.mkdir(parents=True)
    volume_path = output_dir / "volume.npy"
    np.save(volume_path, volume, allow_pickle=False)
    volume_descriptor = register_derived_artifact(
        project, volume_path, source_artifact_ids=[source_id],
        format_id="numpy_array", parse_status="parsed",
        parse_assurance="structurally_validated",
    )
    metadata_path = output_dir / "volume.metadata.json"
    metadata_path.write_text(
        json.dumps({
            "shape": [2, 2, 2],
            "origin_angstrom": [0.0, 0.0, 0.0],
            "voxel_vectors_angstrom": [[1.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 3.0]],
            "field": {"name": "scalar", "unit": "e/angstrom^3"},
        }),
        encoding="utf-8",
    )
    metadata_descriptor = register_derived_artifact(
        project, metadata_path, source_artifact_ids=[source_id],
        format_id="json_records", parse_status="parsed",
        parse_assurance="structurally_validated",
    )
    result = attach_cube_slice_source_data(
        project,
        {"volume_artifact_id": volume_descriptor["artifact_id"], "slice": {"axis": "Z"}, "output_artifacts": {}},
        {"metadata_artifact_id": metadata_descriptor["artifact_id"], "axis": "z", "index": 1},
    )
    descriptor = result["output_artifacts"]["source_data"]
    headers, rows = _csv_rows(project / descriptor["relative_path"])
    assert headers == ["X_angstrom [angstrom]", "Y_angstrom [angstrom]", "slice_value [e/angstrom^3]"]
    assert [float(row[headers[0]]) for row in rows] == [0.0, 1.0, 0.0, 1.0]
    assert [float(row[headers[1]]) for row in rows] == [0.0, 0.0, 2.0, 2.0]
    assert [float(row[headers[2]]) for row in rows] == [1.0, 5.0, 3.0, 7.0]
    assert result["evidence"]["source_data_sha256"] == descriptor["sha256"]


class _FakeColumn:
    def __init__(self, values):
        self.values = np.asarray(values, dtype=float)

    def to_numpy(self, dtype=float):
        return self.values.astype(dtype)


class _FakeFrame:
    def __init__(self, mapping):
        self.mapping = mapping
        self.columns = list(mapping)

    def __getitem__(self, key):
        return _FakeColumn(self.mapping[key])


def test_pdos_toolkit_broadening_merges_spin_channels_and_exports_exact_arrays(tmp_path: Path, monkeypatch):
    import data_analysis.chem_scitoolkit_operations as adapter

    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    alpha = incoming / "calc-ALPHA_k1-1_0.pdos"
    beta = incoming / "calc-BETA_k1-1_0.pdos"
    alpha.write_text(STATE_PDOS, encoding="utf-8")
    beta.write_text(STATE_PDOS, encoding="utf-8")
    manifest = register_inputs(project, incoming, source_class="computational_output")
    artifact_ids = []
    for artifact_id in manifest["artifact_ids"]:
        record = json.loads(
            (project / "registry" / "artifacts" / f"{artifact_id}.json").read_text(encoding="utf-8")
        )
        if record.get("format_id") == "cp2k_pdos":
            artifact_ids.append(artifact_id)
    assert len(artifact_ids) == 2

    calls = []
    def normalize(paths, **kwargs):
        calls.append((list(paths), kwargs))
        is_beta = "BETA" in Path(paths[0]).name
        values = {
            "Energy_[eV]": [-12.0, -10.0, -5.0, 0.0, 5.0, 7.0],
            "s": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6],
            "p": [0.2, 0.3, 0.4, 0.5, 0.6, 0.7],
            "d": [0.3, 0.4, 0.5, 0.6, 0.7, 0.8],
            "f": [0.4, 0.5, 0.6, 0.7, 0.8, 0.9],
        }
        if is_beta:
            values["s"] = [value * 2 for value in values["s"]]
        return {"data": _FakeFrame(values), "metadata": {"parser": "fixture"}}

    class _Viz:
        @staticmethod
        def apply_figure_profile(profile):
            assert profile["background"] == "white"
            assert profile["dpi"] == 600

        @staticmethod
        def save_figure_profiled(fig, path, profile):
            path = Path(path)
            fig.savefig(path, format=path.suffix.lstrip("."), dpi=profile["dpi"], facecolor="white")
            return path

    fake_modules = {
        "cp2k": SimpleNamespace(normalize_cp2k_pdos=normalize),
        "viz": _Viz,
        "version": "fixture",
        "source_sha": "2f5a65d62529ba1477a185dd6d13c9a233fbdf06",
    }
    monkeypatch.setattr(adapter, "_toolkit_modules", lambda: fake_modules)
    result = run_dft_operation(
        "dft.pdos.plot",
        project_root=project,
        artifact_ids=artifact_ids,
        calculation_family="ground_state_dft",
        sigma_hartree=0.03,
        grid_step_hartree=0.002,
        energy_window_ev=[-10.0, 5.0],
    )
    assert result["status"] == "completed"
    assert len(calls) == 2
    assert all(call[1]["energy_alignment"] == "fermi" for call in calls)
    assert all(call[1]["sigma_hartree"] == 0.03 for call in calls)
    assert all(call[1]["grid_step_hartree"] == 0.002 for call in calls)
    evidence = result["evidence"]
    assert evidence["source_data_artifact_id"] and evidence["source_data_sha256"]
    headers, rows = _csv_rows(project / next(
        item["path"] for item in result["outputs"]
        if item["artifact_id"] == evidence["source_data_artifact_id"]
    ))
    energy_header = "Energy_minus_EF_eV [eV]"
    assert [float(row[energy_header]) for row in rows] == [-10.0, -5.0, 0.0, 5.0]
    beta_series = next(item for item in result["result"]["series"] if item["spin_channel"] == "BETA" and item["projection"] == "s")
    beta_header = next(
        item["source_column"] for item in result["result"]["source_data_column_map"]
        if item["artifact_id"] == beta_series["artifact_id"] and item["projection"] == "s"
    )
    assert [float(row[f"{beta_header} [states/eV]"]) for row in rows] == [-0.4, -0.6, -0.8, -1.0]
    assert all(item["source_data_artifact_id"] == evidence["source_data_artifact_id"] for item in result["outputs"] if item["artifact_id"] in evidence["figure_artifact_ids"])


def test_missing_cp2k_pdos_executable_fails_closed_as_unavailable(tmp_path: Path, monkeypatch):
    import data_analysis.chem_scitoolkit_operations as adapter

    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    (incoming / "calc-ALPHA_k1-1_0.pdos").write_text(STATE_PDOS, encoding="utf-8")
    manifest = register_inputs(project, incoming, source_class="computational_output")
    artifact_id = next(
        item for item in manifest["artifact_ids"]
        if json.loads((project / "registry" / "artifacts" / f"{item}.json").read_text(encoding="utf-8")).get("format_id") == "cp2k_pdos"
    )

    def missing_executable(*args, **kwargs):
        raise FileNotFoundError("cp2k-output-tools executable cp2k_pdos was not found")

    fake_modules = {
        "cp2k": SimpleNamespace(normalize_cp2k_pdos=missing_executable),
        "viz": SimpleNamespace(),
        "version": "fixture",
        "source_sha": "2f5a65d62529ba1477a185dd6d13c9a233fbdf06",
    }
    monkeypatch.setattr(adapter, "_toolkit_modules", lambda: fake_modules)
    result = run_chem_scitoolkit_operation(
        "dft.pdos.plot",
        project_root=project,
        artifact_ids=[artifact_id],
        calculation_family="ground_state_dft",
    )
    assert result["status"] == "unavailable"
    assert result["unavailable"]["reason"] == "cp2k_pdos_executable_unavailable"


def test_each_registered_postprocess_operation_calls_adapter_and_persists_analysis_run(tmp_path: Path, monkeypatch):
    import sys
    import types

    import matplotlib.pyplot as plt
    import numpy as np
    import pandas as pd

    import data_analysis.chem_scitoolkit_operations as adapter

    import data_analysis.dft_electronic_properties as electronic_properties

    # This legacy test exercises the external adapter/provenance contract with
    # generic placeholder files; the dedicated electronic-properties tests cover
    # the real Cube density hard gate independently.
    monkeypatch.setattr(
        electronic_properties,
        "validate_bader_density_artifact",
        lambda *_args, **_kwargs: {
            "status": "passed",
            "integrated_electrons": 2.0,
            "expected_valence_electrons": 2.0,
            "relative_error": 0.0,
        },
    )

    class FakeViz:
        @staticmethod
        def apply_figure_profile(profile):
            assert profile["background"] == "white"
            assert profile["dpi"] == 600

        @staticmethod
        def save_figure_profiled(fig, path, profile):
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture figure bytes")
            return path

        @staticmethod
        def create_panel_collage(paths, *, rows, cols, labels=None, figsize=(7.0, 5.0)):
            assert len(paths) == rows * cols
            return plt.figure(figsize=figsize)

    def fake_cube(path, *, field_quantity="unspecified"):
        values = np.arange(16, dtype=float).reshape((2, 2, 4))
        return {
            "path": str(path), "origin": np.zeros(3), "coordinate_unit": "angstrom",
            "grid_dimensions": (2, 2, 4),
            "voxel_vectors": np.eye(3), "values": values,
            "field_quantity": field_quantity,
        }

    def bader_frame():
        return pd.DataFrame({
            "atom_id": [1, 2], "element": ["H", "H"],
            "bader_population": [1.0, 1.0],
        })

    calls = []
    cp2k = types.SimpleNamespace(
        parse_cp2k_hirshfeld_charges=lambda path: pd.DataFrame({
            "atom_id": [1], "element": ["H"], "net_charge": [0.1],
        }),
        estimate_hirshfeld_charges=lambda frame, **kw: frame.assign(
            estimated_hirshfeld_net_charge=[0.1],
            estimated_hirshfeld_population=[0.9],
            charge_method="approximate_calibrated_hirshfeld_estimate",
        ),
        parse_multiwfn_bader_output=lambda text, **kw: bader_frame(),
        load_bader_charges=lambda path, **kw: bader_frame(),
        validate_bader_true_results=lambda frame, **kw: {"passed": True, "electron_count": 2.0},
        read_cube=fake_cube,
        validate_cube_compatibility=lambda first, second, **kw: {"compatible": True, "reasons": []},
        subtract_cube_fields=lambda first, second, **kw: first["values"] - second["values"],
        detect_vacuum_plateau=lambda coords, values, **kw: {
            "passed": True, "mean_potential": 2.0, "selected_point_count": len(coords),
        },
        validate_vacuum_energy_reference=lambda **kw: {
            "supported": True, "vacuum_minus_fermi_eV": 1.0,
        },
        read_cp2k_energy_file=lambda path: pd.DataFrame({
            "step": [1, 2], "time_fs": [0.0, 1.0], "kinetic_energy_au": [1.0, 1.1],
            "temperature_k": [300.0, 301.0], "potential_energy_au": [-2.0, -2.1],
            "conserved_quantity_au": [-1.0, -1.0], "used_time_s": [0.1, 0.1],
        }),
        read_cp2k_colvar=lambda path: pd.DataFrame([[1, 0.0, 0.2, 0.3], [2, 1.0, 0.4, 0.5]]),
        ase_vibrational_analysis=lambda atoms, **kw: {
            "frequencies_cm1": [100.0, 200.0], "mode_scope": kw["mode_scope"],
        },
        ase_harmonic_thermochemistry=lambda frequencies, **kw: {
            "ZPE_eV": 0.1, "U_eV": 0.2, "S_eV_K": 0.001, "F_eV": 0.15,
        },
    )
    multiwfn = types.SimpleNamespace()
    for method_name in (
        "run_esp_surface_analysis", "generate_elf_grid",
        "calculate_cohp_fragments", "calculate_ldos_atom",
    ):
        def run(*args, _name=method_name, **kwargs):
            calls.append(_name)
            return {"status": "success", "returncode": 0, "stdout": _name, "stderr": ""}
        setattr(multiwfn, method_name, run)
    multiwfn.run_bader_charge_analysis = lambda *args, **kwargs: {
        "status": "success", "returncode": 0, "stdout": "Bader fixture", "stderr": "",
    }
    md_analysis = types.SimpleNamespace(
        calculate_diffusion_coefficient=lambda time_ps, msd_angstrom2, **kw: (1.23, 0.99)
    )
    fake_modules = {
        "cp2k": cp2k, "multiwfn": multiwfn, "md_analysis": md_analysis,
        "viz": FakeViz, "version": "fixture", "source_sha": "2f5a65d62529ba1477a185dd6d13c9a233fbdf06",
    }
    monkeypatch.setattr(adapter, "_toolkit_modules", lambda: fake_modules)
    fake_ase = types.ModuleType("ase")
    fake_ase.__path__ = []
    fake_ase_io = types.ModuleType("ase.io")
    fake_ase_io.read = lambda path, index=-1: types.SimpleNamespace(calc=object())
    fake_ase.io = fake_ase_io
    monkeypatch.setitem(sys.modules, "ase", fake_ase)
    monkeypatch.setitem(sys.modules, "ase.io", fake_ase_io)

    operations = [
        ("dft.charge.hirshfeld", {
            "valence_electrons": {"H": 1.0},
            "scaling_factors": {"H": 1.0},
        }),
        ("dft.charge.bader", {
            "expected_atoms": [(1, "H"), (2, "H")],
            "valence_electrons": {"H": 1.0},
            "expected_electron_count": 2.0,
        }),
        ("dft.cube.diff", {"input_count": 2}),
        ("dft.vacuum.reference", {
            "axis": 2, "z_min": 1.0, "z_max": 3.0,
            "max_spread": 0.01, "max_abs_slope": 0.01,
            "reference_zero": "isolated_0d_mt_zero_at_infinity",
            "reference_energy_eV": 1.0, "potential_source": "CP2K_V_HARTREE_CUBE",
            "electronic_method": "QS", "basis_formalism": "GPW",
            "poisson_solver": "MT", "poisson_periodicity": "NONE",
            "potential_sign_corrected": True,
        }),
        ("md.cp2k.ener", {"plot": True}),
        ("md.cp2k.colvar", {}),
        ("md.diffusion.fit", {
            "time_ps": [0.0, 1.0, 2.0, 3.0],
            "msd_angstrom2": [0.0, 2.0, 4.0, 6.0],
        }),
        ("dft.vibrations.ase", {"mode_scope": "full_system"}),
        ("dft.thermochemistry.harmonic", {
            "frequencies_cm1": [100.0, 200.0, 300.0],
            "temperature_K": 300.0, "mode_scope": "full_system",
        }),
        ("dft.multiwfn.esp", {}),
        ("dft.multiwfn.elf", {}),
        ("dft.multiwfn.cohp", {"fragment_1": "1", "fragment_2": "2"}),
        ("dft.multiwfn.ldos", {"atom_index": 1}),
        ("viz.panel.collage", {"input_count": 2, "rows": 1, "cols": 2}),
    ]

    for index, (operation_id, parameters) in enumerate(operations):
        project = tmp_path / f"project-{index}"
        incoming = tmp_path / f"incoming-{index}"
        incoming.mkdir()
        count = int(parameters.pop("input_count", 1))
        for file_index in range(count):
            (incoming / f"source-{file_index}.txt").write_text("registered test input\n", encoding="utf-8")
        manifest = register_inputs(project, incoming, source_class="computational_output")
        result = run_dft_operation(
            operation_id,
            project_root=project,
            artifact_ids=manifest["artifact_ids"],
            **parameters,
        )
        assert result["status"] == "completed", (operation_id, result)
        assert result["analysis_run_id"]
        assert result["outputs"]
        analysis = json.loads(Path(result["analysis_run_path"]).read_text(encoding="utf-8"))
        assert analysis["operation_id"] == operation_id
        assert len(analysis["output_artifact_ids"]) >= 1
        if operation_id == "md.cp2k.colvar":
            assert result["result"]["columns"] == [
                "step", "time_fs", "colvar_1", "metadynamics_potential"
            ]
        if operation_id == "md.cp2k.ener":
            source_evidence = result["evidence"]
            assert source_evidence["source_data_artifact_id"]
            assert source_evidence["source_data_sha256"]
            source_summary = next(
                item for item in result["outputs"]
                if item["artifact_id"] == source_evidence["source_data_artifact_id"]
            )
            _, source_rows = _csv_rows(project / source_summary["path"])
            assert [float(row["time_ps [ps]"]) for row in source_rows] == [0.0, 0.001]
            assert [float(row["conserved_quantity_au [Ha]"]) for row in source_rows] == [-1.0, -1.0]
        if operation_id == "dft.charge.hirshfeld":
            assert result["result"]["is_bader"] is False
            assert result["result"]["approximate_calibrated_estimate"] is True
        if operation_id == "dft.charge.bader":
            assert result["result"]["method"] == "true_multiwfn_density_basin"
        if operation_id == "viz.panel.collage":
            assert result["evidence"]["source_data_artifact_id"]
            assert result["evidence"]["source_data_sha256"]

    assert sorted(calls) == sorted([
        "run_esp_surface_analysis", "generate_elf_grid",
        "calculate_cohp_fragments", "calculate_ldos_atom",
    ])


def test_missing_multiwfn_executable_returns_unavailable_without_fake_outputs(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace

    import data_analysis.chem_scitoolkit_operations as adapter

    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    (incoming / "wavefunction.fchk").write_text("fixture wavefunction\n", encoding="utf-8")
    manifest = register_inputs(project, incoming, source_class="computational_output")
    fake_modules = {
        "cp2k": SimpleNamespace(),
        "multiwfn": SimpleNamespace(
            run_esp_surface_analysis=lambda *args, **kwargs: {
                "status": "unavailable",
                "message": "Multiwfn executable was not found",
            }
        ),
        "md_analysis": SimpleNamespace(),
        "viz": SimpleNamespace(),
        "version": "fixture",
        "source_sha": "2f5a65d62529ba1477a185dd6d13c9a233fbdf06",
    }
    monkeypatch.setattr(adapter, "_toolkit_modules", lambda: fake_modules)
    result = run_chem_scitoolkit_operation(
        "dft.multiwfn.esp",
        project_root=project,
        artifact_ids=manifest["artifact_ids"],
    )
    assert result["status"] == "unavailable"
    assert result["unavailable"]["reason"] == "multiwfn_executable_unavailable"
    assert result["outputs"] == []
