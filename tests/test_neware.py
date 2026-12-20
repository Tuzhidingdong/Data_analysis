from __future__ import annotations

import csv
import json
import sys
import types
import zipfile
from pathlib import Path

import pytest

from data_analysis.neware import NewareInputError, _archive, parse_neware_ndax


def _ndc(p: Path, kind: int, version: int):
    b = bytearray(4096)
    b[0] = kind
    b[2] = version
    p.write_bytes(b)


def _family(folder: Path, version: int = 14):
    folder.mkdir(parents=True)
    _ndc(folder / "data.ndc", 1, version)
    if version in {11, 14, 16, 17}:
        _ndc(folder / "data_step.ndc", 7, version)
        _ndc(folder / "data_runInfo.ndc", 18, version)
    (folder / "TestInfo.xml").write_text("<root/>", encoding="utf-8")
    return folder / "data.ndc"


def test_repack_without_source_mutation(tmp_path: Path):
    folder = tmp_path / "original_received"
    source = _family(folder)
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    archive, tmp, members = _archive(source)
    try:
        assert archive.suffix == ".ndax"
        with zipfile.ZipFile(archive) as z:
            assert set(z.namelist()) == {p.name for p in members}
        assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
    finally:
        if tmp:
            tmp.cleanup()


def test_split_version_requires_companions(tmp_path: Path):
    folder = tmp_path / "incomplete"
    folder.mkdir()
    _ndc(folder / "data.ndc", 1, 14)
    (folder / "TestInfo.xml").write_text("<root/>")
    with pytest.raises(NewareInputError, match="data_step.ndc"):
        _archive(folder)


def test_unknown_version_refused(tmp_path: Path):
    folder = tmp_path / "unknown"
    folder.mkdir()
    _ndc(folder / "data.ndc", 1, 99)
    (folder / "TestInfo.xml").write_text("<root/>")
    with pytest.raises(NewareInputError, match="Unsupported NDC version"):
        _archive(folder)


def test_wrong_companion_type_refused(tmp_path: Path):
    folder = tmp_path / "kind"
    _family(folder)
    _ndc(folder / "data_step.ndc", 5, 14)
    with pytest.raises(NewareInputError, match="expected 7"):
        _archive(folder)


def test_parse_trace_table_report(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    folder = tmp_path / "incoming"
    _family(folder)
    output = tmp_path / "derived" / "ndax"
    fake = types.ModuleType("openreadout")

    class Reader:
        format = "neware-ndax"
        traces = [{"channels": [{"name": "time", "unit": "s"}, {"name": "voltage", "unit": "V"}]}]
        tables = [{"name": "steps", "columns": [{"name": "cycle"}, {"name": "step_type"}]}]

        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def check(self):
            return {"ok": True}

        def read_trace(self, index):
            return [[0.0, 1.0], [3.1, 3.2]]

        def read_table(self, index):
            return [[1.0, 1.0], [1.0, 2.0]]

    fake.File = Reader
    fake.info = lambda path: {"format": {"id": "neware-ndax"}}
    monkeypatch.setitem(sys.modules, "openreadout", fake)
    monkeypatch.setattr("data_analysis.neware.importlib.metadata.version", lambda _: "0.4.0")
    report = parse_neware_ndax(folder, output)
    assert report["ndc_version"] == 14 and report["reader"]["version"] == "0.4.0"
    with (output / "records_trace_00.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    assert rows == [["time [s]", "voltage [V]"], ["0.0", "3.1"], ["1.0", "3.2"]]
    assert json.loads((output / "neware_parse_report.json").read_text())["parse_status"] == "parsed"


def test_output_cannot_be_inside_source(tmp_path: Path):
    folder = tmp_path / "source"
    _family(folder)
    with pytest.raises(ValueError, match="outside"):
        parse_neware_ndax(folder, folder / "derived")


def test_auxiliary_only_is_not_dataset(tmp_path: Path):
    folder = tmp_path / "auxiliary"
    folder.mkdir()
    _ndc(folder / "data_AUX_1_3_1.ndc", 5, 14)
    with pytest.raises(NewareInputError, match="No data.ndc"):
        _archive(folder)
