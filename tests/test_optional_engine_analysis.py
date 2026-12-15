from __future__ import annotations

import csv
import json
import sys
import types
from pathlib import Path

import pytest

from data_analysis import optional_engine_analysis as adapters


def _file(path: Path, content: str = "fixture\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_reacnet_missing_dependency_returns_blocked(monkeypatch, tmp_path):
    source = _file(tmp_path / "bonds.reaxc")
    monkeypatch.setitem(sys.modules, "reacnetgenerator", None)
    result = adapters.analyze_reacnet(source, tmp_path / "out", atom_names=["C", "H"])
    assert result["status"] == "BLOCKED"
    assert result["dependency"] == "reacnetgenerator"
    assert result["install_extra"] == "reacnet"
    assert "optional Python package" in result["reason"]
    assert not (tmp_path / "out" / "analysis_summary.json").exists()


def test_reacnet_mock_generates_normalized_species_and_reaction_rows(monkeypatch, tmp_path):
    source = _file(tmp_path / "bonds.reaxc")
    artifacts_dir = tmp_path / "out" / "reacnet_artifacts"
    artifacts_dir.mkdir(parents=True)
    species = _file(artifacts_dir / "species.txt", "H2O\nCO2\n")
    reactions = _file(artifacts_dir / "reactions.txt", "H2 + O -> H2O\n")
    fake = types.ModuleType("reacnetgenerator")
    calls = {}
    def run(**kwargs):
        calls.update(kwargs)
        return {"artifacts": {"species": str(species), "reactions": str(reactions)},
                "version": "mock-1", "provenance": {"mock": True}}
    fake.run = run
    monkeypatch.setitem(sys.modules, "reacnetgenerator", fake)
    result = adapters.analyze_reacnet(source, tmp_path / "out", atom_names=["H", "O"])
    assert result["status"] == "completed"
    assert calls["input_type"] == "bond"
    assert calls["atomname"] == ["H", "O"]
    summary = json.loads(Path(result["analysis_summary_json"]).read_text())
    assert summary["species"] == ["H2O", "CO2"]
    assert summary["reaction_paths"] == ["H2 + O -> H2O"]
    with Path(result["source_data_csv"]).open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert {row["record_type"] for row in rows} == {"species", "reaction_path"}


def test_reacnet_rejects_empty_semantic_outputs(monkeypatch, tmp_path):
    source = _file(tmp_path / "dump.lammpstrj")
    fake = types.ModuleType("reacnetgenerator")
    fake.run = lambda **kwargs: {"artifacts": {}}
    monkeypatch.setitem(sys.modules, "reacnetgenerator", fake)
    with pytest.raises(adapters.OptionalAnalysisError, match="no semantic"):
        adapters.analyze_reacnet(source, tmp_path / "out", atom_names=["C"], input_type="dump")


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
    result = adapters.analyze_phonopy(yaml, tmp_path / "out", force_sets=force_sets,
                                      mesh=(4, 4, 4), temperature_max=100, temperature_step=100)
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


def test_outputs_refuse_overwrite(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "source_data.csv").write_text("existing", encoding="utf-8")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        adapters._write_outputs(out, "mock", [], {})
