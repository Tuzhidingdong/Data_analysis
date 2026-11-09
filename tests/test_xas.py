from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import pytest

from data_analysis.xas import normalize_xanes, parse_xdi, write_xdi_outputs

def _xdi(path: Path):
    rows = []
    for i in range(101):
        energy = 7000 + i
        # Smooth step centered at 7050 eV with a linear baseline.
        mu = 0.001 * (energy - 7000) + 1.0 / (1.0 + math.exp(-(energy - 7050) / 2.0))
        rows.append((energy, mu, 100000 - i * 10))
    with path.open("w", encoding="utf-8") as stream:
        stream.write("# XDI/1.0\n")
        stream.write("# Element.symbol: Fe\n")
        stream.write("# Element.edge: K\n")
        stream.write("# Column.1: energy eV\n")
        stream.write("# Column.2: mu\n")
        stream.write("# Column.3: i0\n")
        stream.write("#///\n# synthetic reference scan\n#--------------------\n")
        stream.write("# energy mu i0\n")
        for row in rows:
            stream.write(" ".join(str(value) for value in row) + "\n")

def test_parse_xdi_metadata_columns_and_values(tmp_path: Path):
    source = tmp_path / "fe.xdi"
    _xdi(source)
    result = parse_xdi(source)
    assert result["xdi_version"] == "XDI/1.0"
    assert result["column_labels"] == ["energy", "mu", "i0"]
    assert result["columns"]["energy"][0] == 7000
    assert result["metadata"]["Element.symbol"] == "Fe"

def test_parse_xdi_writes_normalized_columnar_csv(tmp_path: Path):
    source = tmp_path / "fe.xdi"
    _xdi(source)
    report = write_xdi_outputs(source, tmp_path / "parsed")
    assert report["row_count"] == 101
    assert (tmp_path / "parsed" / "spectrum.csv").exists()

def test_xanes_edge_jump_normalization_explicit_windows(tmp_path: Path):
    source = tmp_path / "spectrum.csv"
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["energy", "mu"])
        for i in range(101):
            energy = 7000 + i
            mu = 0.001 * (energy - 7000) + 1.0 / (1.0 + math.exp(-(energy - 7050) / 2.0))
            writer.writerow([energy, mu])
    report = normalize_xanes(
        source, tmp_path / "normalized",
        energy_column="energy", mu_column="mu",
        pre_edge_range=(7005, 7020), post_edge_range=(7080, 7095),
        edge_search_range=(7040, 7060),
    )
    assert report["edge_energy_eV"] == pytest.approx(7050, abs=1)
    assert report["edge_step"] > 0.9
    with (tmp_path / "normalized" / "xanes_normalized.csv").open(encoding="utf-8", newline="") as stream:
        data = list(csv.DictReader(stream))
    assert len(data) == 101
    assert data[0]["mu_normalized"]

def test_xanes_refuses_overlapping_windows_and_bad_axis(tmp_path: Path):
    source = tmp_path / "spectrum.csv"
    source.write_text("energy,mu\n1,0\n2,1\n3,1\n4,2\n5,3\n6,4\n", encoding="utf-8")
    with pytest.raises(ValueError):
        normalize_xanes(source, tmp_path / "bad", energy_column="energy", mu_column="mu",
                        pre_edge_range=(1, 4), post_edge_range=(3, 6), edge_energy=2.5)
    source.write_text("energy,mu\n1,0\n3,1\n2,1\n4,2\n5,3\n6,4\n", encoding="utf-8")
    with pytest.raises(ValueError, match="strictly increasing"):
        normalize_xanes(source, tmp_path / "bad2", energy_column="energy", mu_column="mu",
                        pre_edge_range=(1, 2), post_edge_range=(5, 6), edge_energy=3.0)

def test_xanes_requires_explicit_edge_reference(tmp_path: Path):
    source = tmp_path / "spectrum.csv"
    source.write_text("energy,mu\n1,0\n2,1\n3,1\n4,2\n5,3\n6,4\n", encoding="utf-8")
    with pytest.raises(ValueError, match="edge_energy or edge_search_range"):
        normalize_xanes(source, tmp_path / "out", energy_column="energy", mu_column="mu",
                        pre_edge_range=(1, 2), post_edge_range=(5, 6))

def test_xanes_keV_input_is_converted_to_eV_before_fitting(tmp_path: Path):
    source = tmp_path / "spectrum_keV.csv"
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["energy", "mu"])
        for i in range(101):
            energy_ev = 7000 + i
            mu = 0.001 * (energy_ev - 7000) + 1.0 / (1.0 + math.exp(-(energy_ev - 7050) / 2.0))
            writer.writerow([energy_ev / 1000.0, mu])
    report = normalize_xanes(
        source, tmp_path / "normalized",
        energy_column="energy", mu_column="mu",
        pre_edge_range=(7005, 7020), post_edge_range=(7080, 7095),
        edge_search_range=(7040, 7060), energy_unit="keV",
    )
    assert report["input_energy_unit"] == "keV"
    assert report["analysis_energy_unit"] == "eV"
    assert report["edge_energy_eV"] == pytest.approx(7050, abs=1)

def test_xdi_rejects_inconsistent_column_counts(tmp_path: Path):
    source = tmp_path / "bad.xdi"
    source.write_text("# XDI/1.0\n# Column.1: energy eV\n# Column.2: mu\n#///\n#---\n# energy mu\n7000 1\n7001 2 3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="expected"):
        parse_xdi(source)
