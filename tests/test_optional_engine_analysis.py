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


def _mock_reacnet(monkeypatch, artifacts, *, species_reader=None, reaction_reader=None):
    package = types.ModuleType("reacnetgenerator")
    package.__path__ = []
    calls = {}

    def run(**kwargs):
        calls.update(kwargs)
        return {"artifacts": artifacts, "provenance": {"mock": True}}

    package.run = run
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


def test_reacnet_uses_semantic_readers_and_resolves_relative_artifact_paths(monkeypatch, tmp_path):
    source = _file(tmp_path / "bonds.reaxc")
    artifacts_dir = tmp_path / "out" / "reacnet_artifacts"
    _file(artifacts_dir / "species.species", "mock species data")
    _file(artifacts_dir / "reactions.reactionabcd", "mock reaction data")
    calls = _mock_reacnet(
        monkeypatch,
        {"species": "species.species", "reactions": "reactions.reactionabcd"},
    )

    result = adapters.analyze_reacnet(source, tmp_path / "out", atom_names=["H", "O"])

    assert result["status"] == "completed"
    assert calls["input_type"] == "bond"
    assert calls["atomname"] == ["H", "O"]
    assert calls["output_dir"] == str(artifacts_dir.resolve())
    summary = json.loads(Path(result["analysis_summary_json"]).read_text())
    assert summary["species"] == [
        {"species": "H2O", "max_count": 2, "total_observations": 3, "observed_steps": 2},
        {"species": "CO2", "max_count": 1, "total_observations": 1, "observed_steps": 1},
    ]
    assert summary["reaction_paths"] == [{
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


def test_reacnet_rejects_missing_artifacts_and_invalid_species_series(monkeypatch, tmp_path):
    source = _file(tmp_path / "dump.lammpstrj")
    first_artifacts_dir = tmp_path / "out" / "reacnet_artifacts"
    _file(first_artifacts_dir / "species.species")
    _mock_reacnet(
        monkeypatch,
        {"species": str(first_artifacts_dir / "species.species")},
    )
    with pytest.raises(adapters.OptionalAnalysisError, match="both species and reactions"):
        adapters.analyze_reacnet(source, tmp_path / "out", atom_names=["C"], input_type="dump")

    artifacts_dir = tmp_path / "out2" / "reacnet_artifacts"
    _file(artifacts_dir / "species.species")
    _file(artifacts_dir / "reactions.reaction")
    _mock_reacnet(
        monkeypatch,
        {"species": str(artifacts_dir / "species.species"),
         "reactions": str(artifacts_dir / "reactions.reaction")},
        species_reader=lambda path: ([0, 1], {"C": [1]}),
    )
    with pytest.raises(adapters.OptionalAnalysisError, match="series length mismatch"):
        adapters.analyze_reacnet(source, tmp_path / "out2", atom_names=["C"], input_type="dump")


def test_reacnet_rejects_empty_species_catalog(monkeypatch, tmp_path):
    source = _file(tmp_path / "dump.lammpstrj")
    artifacts_dir = tmp_path / "out" / "reacnet_artifacts"
    _file(artifacts_dir / "species.species")
    _file(artifacts_dir / "reactions.reaction")
    _mock_reacnet(
        monkeypatch,
        {"species": str(artifacts_dir / "species.species"),
         "reactions": str(artifacts_dir / "reactions.reaction")},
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
    assert any(row["label"] == "zero_point_energy" and row["y_unit"] == "kJ/mol" for row in rows)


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
            return Result(temperatures=[0.0], free_energy=[1.0],
                          entropy=[0.0], heat_capacity=[0.0])

    fake.load = lambda **kwargs: Phonon()
    monkeypatch.setitem(sys.modules, "phonopy", fake)
    with pytest.raises(adapters.OptionalAnalysisError, match="DOS arrays"):
        adapters.analyze_phonopy(yaml, tmp_path / "out")


def test_outputs_refuse_overwrite(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "source_data.csv").write_text("existing", encoding="utf-8")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        adapters._write_outputs(out, "mock", [], {})
