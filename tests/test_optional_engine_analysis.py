from __future__ import annotations

import csv
import json
import sys
import types
from collections import Counter
from pathlib import Path

import pytest

from data_analysis import optional_engine_analysis as adapters


def _file(path: Path, content: str = "fixture\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _mock_reacnet(
    monkeypatch,
    *,
    species_reader=None,
    reaction_reader=None,
    write_species=True,
    write_simple_reactions=False,
    write_multi_reactions=True,
):
    package = types.ModuleType("reacnetgenerator")
    package.__path__ = []
    calls = {}

    class FakeReacNetGenerator:
        def __init__(self, **kwargs):
            calls["constructor"] = kwargs
            self.kwargs = kwargs

        def runanddraw(self, **kwargs):
            calls["runanddraw"] = kwargs
            calls["temporary_paths"] = {
                key: getattr(self, key) for key in (
                    "originfilename", "hmmfilename",
                    "moleculetempfilename", "moleculetemp2filename",
                )
            }
            outputs = {
                "speciesfilename": "mock species",
                "reactionfilename": "mock single reactions",
                "reactionabcdfilename": "mock multi reactions",
            }
            switches = {
                "speciesfilename": write_species,
                "reactionfilename": write_simple_reactions,
                "reactionabcdfilename": write_multi_reactions,
            }
            for key, enabled in switches.items():
                if enabled:
                    _file(Path(self.kwargs[key]), outputs[key])

    package.ReacNetGenerator = FakeReacNetGenerator
    tools = types.ModuleType("reacnetgenerator.tools")
    tools.read_species = species_reader or (
        lambda path: ([0, 10], {"H2O": [1, 2], "CO2": [0, 1]})
    )
    tools.read_reactions = reaction_reader or (
        lambda path: [(3, Counter({"H2": 1, "O": 1}), "H2 + O -> H2O")]
    )
    monkeypatch.setitem(sys.modules, "reacnetgenerator", package)
    monkeypatch.setitem(sys.modules, "reacnetgenerator.tools", tools)
    return calls


def test_reacnet_missing_dependency_returns_blocked(monkeypatch, tmp_path):
    source = _file(tmp_path / "bonds.reaxc")
    monkeypatch.setitem(sys.modules, "reacnetgenerator", None)
    result = adapters.analyze_reacnet(source, tmp_path / "out", atom_names=["C", "H"])
    assert result["status"] == "BLOCKED"
    assert result["dependency"] == "reacnetgenerator"
    assert result["install_extra"] == "reacnet"
    assert "optional Python package" in result["reason"]
    assert not (tmp_path / "out" / "analysis_summary.json").exists()


def test_reacnet_uses_published_class_api_and_semantic_readers(monkeypatch, tmp_path):
    source = _file(tmp_path / "bonds.reaxc")
    calls = _mock_reacnet(monkeypatch)

    result = adapters.analyze_reacnet(source, tmp_path / "out", atom_names=["H", "O"])

    assert result["status"] == "completed"
    kwargs = calls["constructor"]
    output_root = tmp_path / "out" / "reacnet_artifacts"
    assert kwargs["inputfiletype"] == "bond"
    assert kwargs["inputfilename"] == str(source.resolve())
    assert kwargs["atomname"] == ["H", "O"]
    assert kwargs["runHMM"] is False
    assert kwargs["stepinterval"] == 1
    assert calls["runanddraw"] == {"run": True, "draw": False, "report": False}
    for key in (
        "moleculefilename", "atomroutefilename", "reactionfilename",
        "tablefilename", "imagefilename", "speciesfilename",
        "resultfilename", "jsonfilename", "reactionabcdfilename",
    ):
        assert Path(kwargs[key]).parent == output_root
    for path in calls["temporary_paths"].values():
        assert Path(path).parent == output_root

    summary = json.loads(Path(result["analysis_summary_json"]).read_text())
    assert summary["species"] == [
        {"species": "H2O", "max_count": 2, "total_observations": 3, "observed_steps": 2},
        {"species": "CO2", "max_count": 1, "total_observations": 1, "observed_steps": 1},
    ]
    assert summary["reaction_paths"] == [{
        "reaction_type": "multi_reactant",
        "reaction": "H2 + O -> H2O",
        "occurrences": 3,
        "reactants": {"H2": 1, "O": 1},
    }]
    assert Path(summary["artifacts"]["species"]["path"]).is_absolute()
    with Path(result["source_data_csv"]).open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert sum(row["record_type"] == "species_count" for row in rows) == 4
    reaction_rows = [row for row in rows if row["record_type"] == "reaction_path"]
    assert len(reaction_rows) == 1
    assert reaction_rows[0]["y"] == "3"


def test_reacnet_preserves_negative_integer_step_indices(monkeypatch, tmp_path):
    source = _file(tmp_path / "bonds.reaxc")
    calls = _mock_reacnet(
        monkeypatch,
        species_reader=lambda path: ([-10, 0], {"H2": [1, 2]}),
    )
    result = adapters.analyze_reacnet(source, tmp_path / "out", atom_names=["H"])
    summary = json.loads(Path(result["analysis_summary_json"]).read_text())
    assert summary["species_step_indices"] == [-10, 0]
    assert result["status"] == "completed"

def test_reacnet_missing_species_output_fails_closed(monkeypatch, tmp_path):
    source = _file(tmp_path / "dump.lammpstrj")
    _mock_reacnet(monkeypatch, write_species=False)
    with pytest.raises(adapters.OptionalAnalysisError, match="species.*missing"):
        adapters.analyze_reacnet(source, tmp_path / "out", atom_names=["C"], input_type="dump")


def test_reacnet_rejects_invalid_species_series(monkeypatch, tmp_path):
    source = _file(tmp_path / "dump.lammpstrj")
    _mock_reacnet(
        monkeypatch,
        species_reader=lambda path: ([0, 1], {"C": [1]}),
    )
    with pytest.raises(adapters.OptionalAnalysisError, match="series length mismatch"):
        adapters.analyze_reacnet(source, tmp_path / "out", atom_names=["C"], input_type="dump")


def test_reacnet_rejects_empty_species_catalog(monkeypatch, tmp_path):
    source = _file(tmp_path / "dump.lammpstrj")
    _mock_reacnet(
        monkeypatch,
        species_reader=lambda path: ([0, 1], {}),
    )
    with pytest.raises(adapters.OptionalAnalysisError, match="no species records"):
        adapters.analyze_reacnet(source, tmp_path / "out", atom_names=["C"])


def test_phonopy_missing_dependency_returns_blocked(monkeypatch, tmp_path):
    yaml = _file(tmp_path / "phonopy_params.yaml")
    monkeypatch.setitem(sys.modules, "phonopy", None)
    result = adapters.analyze_phonopy(yaml, tmp_path / "out")
    assert result["status"] == "BLOCKED"
    assert result["dependency"] == "phonopy"
    assert result["install_extra"] == "phonopy"


def test_phonopy_mock_writes_dos_and_thermodynamic_source_data(monkeypatch, tmp_path):
    yaml = _file(tmp_path / "phonopy_params.yaml")
    force_sets = _file(tmp_path / "FORCE_SETS", "mock force sets")
    fake = types.ModuleType("phonopy")
    fake.__version__ = "mock-2"
    calls = {}

    class Result:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class Phonon:
        def run_mesh(self, mesh):
            calls["mesh"] = mesh

        def run_total_dos(self):
            return Result(frequency_points=[0.0, 1.0, 2.0], dos=[0.1, 0.4, 0.2])

        def run_thermal_properties(self, **kwargs):
            calls["thermal"] = kwargs
            return Result(temperatures=[0.0, 100.0], free_energy=[1.0, 0.5],
                          entropy=[0.0, 2.0], heat_capacity=[0.0, 3.0],
                          zero_point_energy=1.25)

    fake.load = lambda **kwargs: (calls.update(kwargs) or Phonon())
    monkeypatch.setitem(sys.modules, "phonopy", fake)
    result = adapters.analyze_phonopy(
        yaml, tmp_path / "out", force_sets=force_sets, mesh=(4, 4, 4),
        temperature_max=100, temperature_step=100,
    )
    assert result["status"] == "completed"
    assert calls["force_sets_filename"] == str(force_sets.resolve())
    assert calls["mesh"] == [4, 4, 4]
    summary = json.loads(Path(result["analysis_summary_json"]).read_text())
    assert summary["thermodynamics"]["zero_point_energy"] == pytest.approx(1.25)
    assert summary["dos"]["point_count"] == 3
    with Path(result["source_data_csv"]).open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert sum(row["record_type"] == "phonon_dos" for row in rows) == 3
    assert sum(row["record_type"] == "thermal" for row in rows) == 6
    assert any(row["label"] == "zero_point_energy" and row["y_unit"] == "kJ/mol per primitive cell" for row in rows)


def test_phonopy_rejects_mismatched_dos_and_thermal_arrays(monkeypatch, tmp_path):
    yaml = _file(tmp_path / "phonopy_params.yaml")
    fake = types.ModuleType("phonopy")

    class Result:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class Phonon:
        def run_mesh(self, mesh):
            pass

        def run_total_dos(self):
            return Result(frequency_points=[0.0, 1.0], dos=[0.1])

        def run_thermal_properties(self, **kwargs):
            # Phonopy 2.x exposes a tuple instead of modern per-field arrays.
            return Result(
                temperatures=[0.0],
                thermal_properties=([0.0], [1.0], [0.0], [0.0]),
                zero_point_energy=0.75,
            )

    fake.load = lambda **kwargs: Phonon()
    monkeypatch.setitem(sys.modules, "phonopy", fake)
    force_sets = _file(tmp_path / "FORCE_SETS")
    with pytest.raises(adapters.OptionalAnalysisError, match="DOS arrays"):
        adapters.analyze_phonopy(yaml, tmp_path / "out", force_sets=force_sets)


def test_phonopy_supports_legacy_thermal_properties_tuple(monkeypatch, tmp_path):
    yaml = _file(tmp_path / "phonopy_params.yaml", "force_constants:\n  - [[[1.0, 0.0, 0.0]]]\n")
    fake = types.ModuleType("phonopy")
    fake.__version__ = "2.20.0"

    class Result:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class Phonon:
        def run_mesh(self, mesh):
            pass

        def run_total_dos(self):
            # In Phonopy 2.20, run_total_dos sets the property and returns None.
            return None

        @property
        def total_dos(self):
            return Result(frequency_points=[0.0, 1.0], dos=[0.2, 0.3])

        def run_thermal_properties(self, **kwargs):
            return None

        @property
        def thermal_properties(self):
            return Result(
                temperatures=[0.0, 100.0],
                thermal_properties=([0.0, 100.0], [0.8, 0.4], [0.0, 2.0], [0.0, 3.0]),
                zero_point_energy=0.6,
            )

    fake.load = lambda **kwargs: Phonon()
    monkeypatch.setitem(sys.modules, "phonopy", fake)
    result = adapters.analyze_phonopy(
        yaml, tmp_path / "out", temperature_max=100, temperature_step=100
    )
    summary = json.loads(Path(result["analysis_summary_json"]).read_text())
    assert summary["software_version"] == "2.20.0"
    assert summary["thermodynamics"]["free_energy"] == [0.8, 0.4]
    assert summary["thermodynamics"]["molar_basis"] == "per primitive cell"
    assert summary["thermodynamics"]["zero_point_energy"] == pytest.approx(0.6)


def test_reacnet_refuses_existing_outputs_before_running_engine(monkeypatch, tmp_path):
    source = _file(tmp_path / "bonds.reaxc")
    output = tmp_path / "out"
    output.mkdir()
    _file(output / "analysis_summary.json", "{}")
    calls = _mock_reacnet(monkeypatch)
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        adapters.analyze_reacnet(source, output, atom_names=["H"])
    assert "constructor" not in calls


def test_reacnet_refuses_existing_engine_artifacts(monkeypatch, tmp_path):
    source = _file(tmp_path / "bonds.reaxc")
    output = tmp_path / "out"
    _file(output / "reacnet_artifacts" / "existing.txt", "preserve me")
    calls = _mock_reacnet(monkeypatch)
    with pytest.raises(FileExistsError, match="existing ReacNetGenerator artifacts"):
        adapters.analyze_reacnet(source, output, atom_names=["H"])
    assert "constructor" not in calls


def test_phonopy_requires_explicit_force_sets_instead_of_cwd_fallback(monkeypatch, tmp_path):
    yaml = _file(tmp_path / "phonopy.yaml", "unit_cell: {}\n")
    unrelated = _file(tmp_path / "FORCE_SETS", "unrelated calculation\n")
    monkeypatch.chdir(tmp_path)
    fake = types.ModuleType("phonopy")
    calls = {}
    fake.load = lambda **kwargs: calls.update(kwargs)
    monkeypatch.setitem(sys.modules, "phonopy", fake)
    with pytest.raises(adapters.OptionalAnalysisError, match="pass force_sets="):
        adapters.analyze_phonopy(yaml, tmp_path / "out")
    assert calls == {}
    assert unrelated.read_text(encoding="utf-8") == "unrelated calculation\n"


def test_phonopy_accepts_embedded_force_constants_without_cwd_lookup(monkeypatch, tmp_path):
    yaml = _file(tmp_path / "phonopy_params.yaml", "force_constants:\n  - [[[1.0, 0.0, 0.0]]]\n")
    fake = types.ModuleType("phonopy")
    calls = {}

    class Result:
        frequency_points = [0.0, 1.0]
        dos = [0.1, 0.2]
        temperatures = [0.0]
        free_energy = [1.0]
        entropy = [0.0]
        heat_capacity = [0.0]
        zero_point_energy = 0.5

    class Phonon:
        def run_mesh(self, mesh):
            pass

        def run_total_dos(self):
            return Result()

        def run_thermal_properties(self, **kwargs):
            return Result()

    fake.load = lambda **kwargs: (calls.update(kwargs) or Phonon())
    monkeypatch.setitem(sys.modules, "phonopy", fake)
    result = adapters.analyze_phonopy(yaml, tmp_path / "out")
    assert result["status"] == "completed"
    assert calls == {"phonopy_yaml": str(yaml.resolve())}

def test_phonopy_yaml_force_data_scanner_handles_first_atoms_forces(monkeypatch, tmp_path):
    yaml = _file(
        tmp_path / "phonopy_disp.yaml",
        "dataset:\\n  first_atoms:\\n  - number: 1\\n    displacement: [0.01, 0.0, 0.0]\\n    forces:\\n    - [0.1, 0.0, 0.0]\\n",
    )
    assert adapters._phonopy_yaml_has_force_data(yaml) is True

def test_phonopy_yaml_scanner_rejects_empty_force_arrays(tmp_path):
    yaml = _file(tmp_path / "phonopy.yaml", "force_constants: []\n")
    assert adapters._phonopy_yaml_has_force_data(yaml) is False


def test_phonopy_yaml_scanner_rejects_null_force_data(tmp_path):
    yaml = _file(tmp_path / "phonopy.yaml", "force_constants: null\n")
    assert adapters._phonopy_yaml_has_force_data(yaml) is False

def test_outputs_refuse_overwrite(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "source_data.csv").write_text("existing", encoding="utf-8")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        adapters._write_outputs(out, "mock", [], {})
