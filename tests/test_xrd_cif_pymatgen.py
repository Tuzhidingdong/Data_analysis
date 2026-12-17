from __future__ import annotations

import math
import sys
import types
from pathlib import Path

import pytest

from data_analysis.xrd_cif_library import index_cif_library
from data_analysis.xrd_backends.pymatgen_sim import (
    match_experimental_peaks,
    simulate_pattern,
)

SI_CIF = """data_silicon
_chemical_formula_sum 'Si'
_space_group_name_H-M_alt 'F d -3 m'
_space_group_name_Hall 'F 4d 2 3 -1d'
_space_group_name_H-M_alt_description 'International Tables origin choice 1'
_cell_length_a 5.4309
_cell_length_b 5.4309
_cell_length_c 5.4309
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
_space_group_IT_number 227
_symmetry_Int_Tables_number 227
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
Si1 Si 0.00000 0.00000 0.00000
"""


def _fake_pymatgen(monkeypatch: pytest.MonkeyPatch) -> None:
    core = types.ModuleType("pymatgen.core")

    class Lattice:
        a = b = c = 5.4309
        alpha = beta = gamma = 90.0
        volume = 160.191

    class Composition:
        reduced_formula = "Si"

    class Structure:
        lattice = Lattice()
        composition = Composition()

        @classmethod
        def from_file(cls, _path: str):
            return cls()

    core.Structure = Structure

    xrd = types.ModuleType("pymatgen.analysis.diffraction.xrd")

    class Pattern:
        def __init__(self, wavelength: float):
            self.d_hkls = [5.4309 / math.sqrt(h*h + k*k + l_index*l_index)
                           for h, k, l_index in ((1, 1, 1), (2, 2, 0), (3, 1, 1))]
            self.x = [math.degrees(2 * math.asin(wavelength / (2 * d))) for d in self.d_hkls]
            self.y = [100.0, 60.0, 30.0]
            self.hkls = [
                [{"hkl": hkl, "multiplicity": mult}]
                for hkl, mult in (((1, 1, 1), 8), ((2, 2, 0), 12), ((3, 1, 1), 24))
            ]

    class XRDCalculator:
        def __init__(self, *, wavelength: float, symprec: float):
            assert wavelength > 0
            assert symprec >= 0
            self.wavelength = wavelength

        def get_pattern(self, _structure, *, two_theta_range):
            assert two_theta_range == (10.0, 80.0)
            return Pattern(self.wavelength)

    xrd.XRDCalculator = XRDCalculator
    pymatgen = types.ModuleType("pymatgen")
    analysis = types.ModuleType("pymatgen.analysis")
    diffraction = types.ModuleType("pymatgen.analysis.diffraction")
    monkeypatch.setitem(sys.modules, "pymatgen", pymatgen)
    monkeypatch.setitem(sys.modules, "pymatgen.core", core)
    monkeypatch.setitem(sys.modules, "pymatgen.analysis", analysis)
    monkeypatch.setitem(sys.modules, "pymatgen.analysis.diffraction", diffraction)
    monkeypatch.setitem(sys.modules, "pymatgen.analysis.diffraction.xrd", xrd)


def _tree_snapshot(root: Path) -> dict[str, tuple[str, bytes | None, int]]:
    paths = [root, *sorted(root.rglob("*"))]
    result = {}
    for path in paths:
        relative = "." if path == root else str(path.relative_to(root))
        stat = path.stat()
        result[relative] = (
            "directory" if path.is_dir() else "file",
            path.read_bytes() if path.is_file() else None,
            stat.st_mtime_ns,
        )
    return result


def test_missing_pymatgen_returns_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cif = tmp_path / "silicon.cif"
    cif.write_text(SI_CIF, encoding="utf-8")
    monkeypatch.setitem(sys.modules, "pymatgen", None)

    result = simulate_pattern(
        cif, wavelength_angstrom=1.5406, two_theta_range=(10, 80)
    )

    assert result["status"] == "BLOCKED"
    assert result["reason_code"] == "tool_unavailable"
    assert result["dependency"] == "pymatgen"
    assert result["install_extra"] == "materials"


def test_wavelength_is_required_and_validated(tmp_path: Path):
    cif = tmp_path / "silicon.cif"
    cif.write_text(SI_CIF, encoding="utf-8")
    with pytest.raises(ValueError, match="wavelength_angstrom"):
        simulate_pattern(cif, two_theta_range=(10, 80))
    for value in (None, 0, -1, float("nan"), float("inf"), True, "CuKa"):
        with pytest.raises(ValueError, match="wavelength_angstrom"):
            simulate_pattern(
                cif, wavelength_angstrom=value, two_theta_range=(10, 80)
            )


def test_mocked_si_pattern_has_expected_111_220_311_peaks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cif = tmp_path / "silicon.cif"
    cif.write_text(SI_CIF, encoding="utf-8")
    _fake_pymatgen(monkeypatch)

    result = simulate_pattern(
        cif, wavelength_angstrom=1.5406, two_theta_range=(10, 80)
    )

    assert result["status"] == "completed"
    assert result["cif_sha256"]
    assert result["structure"]["formula"] == "Si"
    assert result["structure"]["a"] == pytest.approx(5.4309)
    assert len(result["peaks"]) == 3
    for peak, hkl in zip(result["peaks"], ((1, 1, 1), (2, 2, 0), (3, 1, 1)), strict=True):
        d = 5.4309 / math.sqrt(sum(v*v for v in hkl))
        theta = math.degrees(2 * math.asin(1.5406 / (2 * d)))
        assert peak["d_spacing_angstrom"] == pytest.approx(d, abs=1e-8)
        assert peak["two_theta_deg"] == pytest.approx(theta, abs=1e-8)
        assert peak["hkls"][0]["hkl"] == list(hkl)


def test_real_pymatgen_si_calculation_when_installed(tmp_path: Path):
    pytest.importorskip("pymatgen.core")
    from pymatgen.core import Structure

    cif = tmp_path / "silicon.cif"
    cif.write_text(SI_CIF, encoding="utf-8")

    structure = Structure.from_file(str(cif))
    assert len(structure) == 8
    assert structure.composition.reduced_formula == "Si"
    expected_sites = {
        (0.0, 0.0, 0.0),
        (0.0, 0.5, 0.5),
        (0.5, 0.0, 0.5),
        (0.5, 0.5, 0.0),
        (0.75, 0.25, 0.75),
        (0.75, 0.75, 0.25),
        (0.25, 0.25, 0.25),
        (0.25, 0.75, 0.75),
    }
    actual_sites = {
        tuple(round(float(value) % 1.0, 6) for value in site.frac_coords)
        for site in structure
    }
    assert actual_sites == expected_sites

    result = simulate_pattern(
        cif, wavelength_angstrom=1.5406, two_theta_range=(20, 65)
    )

    assert result["status"] == "completed"
    wanted = {(1, 1, 1): 3, (2, 2, 0): 8, (3, 1, 1): 11}
    found = {}
    for peak in result["peaks"]:
        for item in peak["hkls"]:
            hkl = tuple(item["hkl"])
            if hkl in wanted:
                found[hkl] = peak
    assert set(found) == set(wanted)
    for hkl, squared in wanted.items():
        d = 5.4309 / math.sqrt(squared)
        theta = math.degrees(2 * math.asin(1.5406 / (2 * d)))
        assert found[hkl]["d_spacing_angstrom"] == pytest.approx(d, abs=0.03)
        assert found[hkl]["two_theta_deg"] == pytest.approx(theta, abs=0.15)


def test_allowed_include_and_exclude_element_filters(tmp_path: Path):
    cif_dir = tmp_path / "library"
    cif_dir.mkdir()
    (cif_dir / "si.cif").write_text(SI_CIF, encoding="utf-8")
    (cif_dir / "oxide.cif").write_text(
        "data_silica\n_chemical_formula_sum 'Si O2'\n_space_group_name_H-M_alt 'P 3 2 1'\n",
        encoding="utf-8",
    )

    only_si = index_cif_library(cif_dir, allowed_elements={"Si"})
    si_and_o = index_cif_library(cif_dir, allowed_elements={"Si", "O"})
    requires_o = index_cif_library(cif_dir, include_elements={"O"})
    excludes_o = index_cif_library(cif_dir, exclude_elements={"O"})

    assert {record.formula for record in only_si.records} == {"Si"}
    assert {record.formula for record in si_and_o.records} == {"Si", "Si O2"}
    assert {record.formula for record in requires_o.records} == {"Si O2"}
    assert {record.formula for record in excludes_o.records} == {"Si"}


def test_unmatched_experimental_peaks_are_reported_without_phase_confirmation():
    calculated = [
        {"two_theta_deg": 28.44, "d_spacing_angstrom": 3.136, "hkls": [[1, 1, 1]]},
        {"two_theta_deg": 47.30, "d_spacing_angstrom": 1.919, "hkls": [[2, 2, 0]]},
    ]
    experimental = [
        {"two_theta_deg": 28.46, "d_spacing_angstrom": 3.135},
        {"two_theta_deg": 33.10, "d_spacing_angstrom": 2.705},
        {"two_theta_deg": 47.31, "d_spacing_angstrom": 1.918},
    ]

    result = match_experimental_peaks(
        experimental, calculated,
        two_theta_tolerance_deg=0.1, d_rel_tolerance=0.01,
    )

    assert result["matched_theoretical_peak_count"] == 2
    assert result["coverage"] == pytest.approx(1.0)
    assert [peak["two_theta_deg"] for peak in result["unmatched_peaks"]] == [33.10]
    assert result["matches"][0]["delta_two_theta_deg"] == pytest.approx(0.02)
    assert result["match_status"] == "candidate_match_only"
    assert "does not confirm" in result["interpretation"]


def test_cif_index_is_read_only_and_json_serializable(tmp_path: Path):
    library = tmp_path / "library"
    nested = library / "nested"
    nested.mkdir(parents=True)
    cif = nested / "silicon.cif"
    cif.write_text(SI_CIF, encoding="utf-8")
    before = _tree_snapshot(library)

    index = index_cif_library(library, source_tag="local-reference")
    serialized = index.to_dict()

    assert _tree_snapshot(library) == before
    assert serialized["cif_count"] == 1
    record = serialized["records"][0]
    assert set(record) == {
        "cif_id", "path", "sha256", "formula", "elements", "space_group", "source_tag"
    }
    assert record["elements"] == ["Si"]
    assert record["space_group"] == "Fd-3m"
    assert record["source_tag"] == "local-reference"
    assert len(record["sha256"]) == 64
