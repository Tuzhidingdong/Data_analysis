from __future__ import annotations

import json
from pathlib import Path

import pytest

from data_analysis import md_readers
from data_analysis.artifact_store import resolve_artifact_path
from data_analysis.register import register_inputs


ENER = """# Step Nr. Time[fs] Kin.[a.u.] Temp[K] Pot.[a.u.] Cons Qty[a.u.] UsedTime[s]
0 0.0 1.25 300.0 -2.50 -1.10 0.010
1 0.5 1.50 310.0 -2.75 -1.05 0.020
2 1.0 1.75 320.0 -3.00 -0.95 0.030
"""

COLUMNS = [
    "step",
    "time_fs",
    "kinetic_energy_au",
    "temperature_k",
    "potential_energy_au",
    "conserved_quantity_au",
    "used_time_s",
]

VALUES = {
    "step": [0, 1, 2],
    "time_fs": [0.0, 0.5, 1.0],
    "kinetic_energy_au": [1.25, 1.50, 1.75],
    "temperature_k": [300.0, 310.0, 320.0],
    "potential_energy_au": [-2.50, -2.75, -3.00],
    "conserved_quantity_au": [-1.10, -1.05, -0.95],
    "used_time_s": [0.010, 0.020, 0.030],
}


class _Frame:
    """Small DataFrame-shaped fixture; no pandas dependency in the adapter tests."""

    def __init__(self, values: dict[str, list[float]]):
        self.columns = list(values)
        self.values = values

    def __getitem__(self, name: str):
        return self.values[name]


def _project(tmp_path: Path, content: str = ENER) -> tuple[Path, str, Path]:
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = incoming / "sample.ener"
    source.write_text(content, encoding="utf-8")
    manifest = register_inputs(project, source, source_class="computational_output")
    return project, manifest["artifact_ids"][0], source


def _install_reader_fakes(monkeypatch, values: dict[str, list[float]] | None = None):
    monkeypatch.setattr(
        md_readers,
        "_installed_chem_scitoolkit_source_sha",
        lambda: md_readers.CHEM_SCI_TOOLKIT_SOURCE_SHA,
    )
    frame = _Frame(values if values is not None else VALUES)
    monkeypatch.setattr(md_readers, "_load_cp2k_energy_reader", lambda: lambda path: frame)
    return frame


def test_structured_energy_reader_maps_all_seven_fields_and_units(tmp_path: Path, monkeypatch):
    project, artifact_id, _ = _project(tmp_path)
    _install_reader_fakes(monkeypatch)

    result = md_readers.read_cp2k_energy_artifact(project, artifact_id)

    assert result["status"] == "parsed"
    assert result["reader_id"] == "chem-scitoolkit-cp2k-energy"
    assert result["reader_api"] == "my_sci_toolkit.simulation.cp2k.read_cp2k_energy_file"
    assert result["reader_source_sha"] == md_readers.CHEM_SCI_TOOLKIT_SOURCE_SHA
    assert result["n_records"] == 3
    assert result["step"] == [0, 1, 2]
    assert result["time_fs"] == [0.0, 0.5, 1.0]
    assert result["time_ps"] == [0.0, 0.0005, 0.001]
    assert result["kinetic_energy_hartree"] == [1.25, 1.50, 1.75]
    assert result["temperature_K"] == [300.0, 310.0, 320.0]
    assert result["potential_energy_hartree"] == [-2.50, -2.75, -3.00]
    assert result["conserved_quantity_hartree"] == [-1.10, -1.05, -0.95]
    assert result["used_time_s"] == [0.010, 0.020, 0.030]
    assert result["units"] == {
        "step": "1",
        "time_fs": "fs",
        "time_ps": "ps",
        "kinetic_energy_hartree": "hartree",
        "temperature_K": "K",
        "potential_energy_hartree": "hartree",
        "conserved_quantity_hartree": "hartree",
        "used_time_s": "s",
    }
    assert not any("total_energy" in key.lower() for key in result)
    assert not any("total_energy" in key.lower() for key in result["units"])
    json.dumps(result, allow_nan=False)


def test_reader_rejects_unexpected_or_incomplete_structured_schema(tmp_path: Path, monkeypatch):
    project, artifact_id, _ = _project(tmp_path)
    malformed_variants = []
    missing_column = dict(VALUES)
    missing_column.pop("potential_energy_au")
    malformed_variants.append(missing_column)
    extra_column = dict(VALUES)
    extra_column["unregistered_extra"] = [1.0, 2.0, 3.0]
    malformed_variants.append(extra_column)

    for malformed in malformed_variants:
        _install_reader_fakes(monkeypatch, malformed)
        with pytest.raises(ValueError, match="unexpected schema"):
            md_readers.read_cp2k_energy_artifact(project, artifact_id)


def test_reader_rejects_empty_seven_column_table(tmp_path: Path, monkeypatch):
    project, artifact_id, _ = _project(tmp_path)
    empty = {name: [] for name in COLUMNS}
    _install_reader_fakes(monkeypatch, empty)

    with pytest.raises(ValueError, match="empty or have different lengths"):
        md_readers.read_cp2k_energy_artifact(project, artifact_id)


@pytest.mark.parametrize(
    ("column", "values", "message"),
    [
        ("kinetic_energy_au", [1.25, float("nan"), 1.75], "non-finite"),
        ("temperature_k", [300.0, float("inf"), 320.0], "non-finite"),
        ("time_fs", [0.0, 0.5, 0.5], "strictly increasing"),
        ("step", [0, 1.5, 2], "must be integers"),
    ],
)
def test_reader_fails_closed_on_invalid_values(
    tmp_path: Path, monkeypatch, column: str, values: list[float], message: str
):
    project, artifact_id, _ = _project(tmp_path)
    data = {name: list(items) for name, items in VALUES.items()}
    data[column] = values
    _install_reader_fakes(monkeypatch, data)

    with pytest.raises(ValueError, match=message):
        md_readers.read_cp2k_energy_artifact(project, artifact_id)


def test_reader_checks_installed_pep610_repository_and_exact_commit(monkeypatch):
    expected = md_readers.CHEM_SCI_TOOLKIT_SOURCE_SHA

    class _Distribution:
        def __init__(self, document: dict):
            self.document = document

        def read_text(self, name: str):
            assert name == "direct_url.json"
            return json.dumps(self.document)

    valid = _Distribution({
        "url": "https://github.com/Tuzhidingdong/chem-scitoolkit.git",
        "vcs_info": {"vcs": "git", "commit_id": expected},
    })
    monkeypatch.setattr(md_readers.importlib.metadata, "distribution", lambda name: valid)
    assert md_readers._installed_chem_scitoolkit_source_sha() == expected

    wrong_commit = _Distribution({
        "url": "https://github.com/Tuzhidingdong/chem-scitoolkit.git",
        "vcs_info": {"vcs": "git", "commit_id": "87a061b309bbb9fdf4461d2d1d2873dbfd8681fb"},
    })
    monkeypatch.setattr(md_readers.importlib.metadata, "distribution", lambda name: wrong_commit)
    with pytest.raises(md_readers.MDReaderUnavailable, match="source revision mismatch"):
        md_readers._installed_chem_scitoolkit_source_sha()


def test_reader_blocks_when_runtime_source_metadata_is_missing(monkeypatch):
    class _Distribution:
        def read_text(self, name: str):
            return None

    monkeypatch.setattr(
        md_readers.importlib.metadata, "distribution", lambda name: _Distribution()
    )
    with pytest.raises(md_readers.MDReaderUnavailable, match="direct_url.json is missing"):
        md_readers._installed_chem_scitoolkit_source_sha()


def test_reader_rechecks_source_sha_after_structured_parse(tmp_path: Path, monkeypatch):
    project, artifact_id, incoming_source = _project(tmp_path)
    registered_copy = resolve_artifact_path(project, artifact_id)
    assert registered_copy != incoming_source
    frame = _Frame(VALUES)
    monkeypatch.setattr(
        md_readers, "_installed_chem_scitoolkit_source_sha",
        lambda: md_readers.CHEM_SCI_TOOLKIT_SOURCE_SHA,
    )

    def mutate_during_read(path):
        assert Path(path).resolve() == registered_copy.resolve()
        registered_copy.write_text(
            registered_copy.read_text(encoding="utf-8") + "# changed\\n",
            encoding="utf-8",
        )
        return frame

    monkeypatch.setattr(md_readers, "_load_cp2k_energy_reader", lambda: mutate_during_read)
    with pytest.raises(ValueError, match="ARTIFACT_CHANGED_DURING_READ"):
        md_readers.read_cp2k_energy_artifact(project, artifact_id)

    assert incoming_source.read_text(encoding="utf-8") == ENER

def test_reader_preserves_sixteen_mib_resource_guard(tmp_path: Path):
    project, artifact_id, _ = _project(tmp_path)
    with pytest.raises(ValueError, match="RESOURCE_LIMIT"):
        md_readers.read_cp2k_energy_artifact(project, artifact_id, max_file_bytes=4)


def test_reader_capability_marks_unverified_source_unavailable(monkeypatch):
    class _Distribution:
        def read_text(self, name: str):
            return None

    monkeypatch.setattr(
        md_readers.importlib.metadata, "distribution", lambda name: _Distribution()
    )
    monkeypatch.setattr(md_readers, "_distribution_version", lambda name: "test-version")
    monkeypatch.setattr(md_readers.importlib.util, "find_spec", lambda module: object())

    readers = md_readers.list_md_readers()
    energy_reader = next(
        item for item in readers if item["reader_id"] == "chem-scitoolkit-cp2k-energy"
    )
    assert energy_reader["available"] is False
    assert energy_reader["source_verified"] is False
    assert "direct_url.json is missing" in energy_reader["availability_reason"]


def test_cell_dimensions_use_ase_cell_api_and_preserve_empty_or_invalid_semantics():
    ase_cell_module = pytest.importorskip("ase.cell")
    Cell = ase_cell_module.Cell

    class _Atoms:
        def __init__(self, cell):
            self.cell = cell

    orthogonal = Cell([
        [10.0, 0.0, 0.0],
        [0.0, 20.0, 0.0],
        [0.0, 0.0, 30.0],
    ])
    assert md_readers._cell_dimensions_from_atoms(_Atoms(orthogonal)) == pytest.approx(
        [10.0, 20.0, 30.0, 90.0, 90.0, 90.0]
    )

    triclinic_parameters = [3.0, 4.0, 5.0, 70.0, 80.0, 75.0]
    triclinic = Cell.fromcellpar(triclinic_parameters)
    assert md_readers._cell_dimensions_from_atoms(_Atoms(triclinic)) == pytest.approx(
        triclinic_parameters
    )

    assert md_readers._cell_dimensions_from_atoms(_Atoms(None)) is None
    assert md_readers._cell_dimensions_from_atoms(
        _Atoms(Cell([[0.0, 0.0, 0.0]] * 3))
    ) is None

    partial = Cell([
        [10.0, 0.0, 0.0],
        [0.0, 10.0, 0.0],
        [0.0, 0.0, 0.0],
    ])
    with pytest.raises(ValueError, match="incomplete or singular"):
        md_readers._cell_dimensions_from_atoms(_Atoms(partial))

    singular = Cell([
        [10.0, 0.0, 0.0],
        [20.0, 0.0, 0.0],
        [0.0, 0.0, 10.0],
    ])
    with pytest.raises(ValueError, match="incomplete or singular"):
        md_readers._cell_dimensions_from_atoms(_Atoms(singular))
