from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest

from data_analysis.cp2k_cube import parse_cube_file
from data_analysis.dft_electronic_properties import validate_bader_density_artifact
from data_analysis.dft_operations import run_dft_operation
from data_analysis.register import register_inputs

BOHR_TO_ANGSTROM = 0.529177210903


def _cube_text(
    values: np.ndarray,
    *,
    vectors_angstrom=((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    origin_angstrom=(0.0, 0.0, 0.0),
) -> str:
    values = np.asarray(values, dtype=float)
    if values.ndim != 3:
        raise ValueError("synthetic Cube values must be three-dimensional")
    vectors_bohr = np.asarray(vectors_angstrom, dtype=float) / BOHR_TO_ANGSTROM
    origin_bohr = np.asarray(origin_angstrom, dtype=float) / BOHR_TO_ANGSTROM
    lines = [
        "Synthetic scalar volumetric field",
        "Generated only for unit testing",
        f"1 {origin_bohr[0]:.16g} {origin_bohr[1]:.16g} {origin_bohr[2]:.16g}",
    ]
    for count, vector in zip(values.shape, vectors_bohr):
        lines.append(f"{count} {vector[0]:.16g} {vector[1]:.16g} {vector[2]:.16g}")
    lines.append("1 0.0 0.0 0.0 0.0")
    flat = values.ravel(order="C")
    lines.extend(
        " ".join(f"{value:.16e}" for value in flat[start:start + 6])
        for start in range(0, flat.size, 6)
    )
    return "\n".join(lines) + "\n"


def _register_cube(
    project: Path,
    incoming: Path,
    name: str,
    values: np.ndarray,
    *,
    quantity: str = "electron_density",
    bader_eligible: bool = True,
    field_unit: str = "e/angstrom^3",
    vectors_angstrom=((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    origin_angstrom=(0.0, 0.0, 0.0),
) -> str:
    incoming.mkdir(parents=True, exist_ok=True)
    source = incoming / name
    source.write_text(
        _cube_text(values, vectors_angstrom=vectors_angstrom, origin_angstrom=origin_angstrom),
        encoding="ascii",
    )
    manifest = register_inputs(
        project,
        source,
        source_class="computational_output",
        format_id="gaussian_cube",
        provenance={
            "field_quantity": quantity,
            "field_unit": field_unit,
            "bader_eligible": bader_eligible,
        },
    )
    assert len(manifest["artifact_ids"]) == 1
    return manifest["artifact_ids"][0]


def _register_pdos(
    project: Path,
    incoming: Path,
    filename: str,
    rows: str,
    *,
    spin: str | None = None,
    group_label: str | None = None,
    scope: dict[str, str] | None = None,
) -> str:
    incoming.mkdir(parents=True, exist_ok=True)
    source = incoming / filename
    source.write_text(
        "# Projected DOS for atomic kind M at iteration step i = 1\n"
        "# E(Fermi) = 0.000000 eV\n"
        "# MO Energy[eV] Occupation s p d\n"
        + rows,
        encoding="utf-8",
    )
    provenance = {
        key: value
        for key, value in {
            "spin": spin,
            "group_label": group_label,
            "scope": scope,
        }.items()
        if value is not None
    }
    manifest = register_inputs(
        project,
        source,
        source_class="computational_output",
        format_id="cp2k_pdos",
        provenance=provenance,
    )
    return manifest["artifact_ids"][0]


def test_cdd_gaussian_cube_round_trip_planar_profile_and_lineage(tmp_path: Path):
    project = tmp_path / "project"
    shape = (5, 4, 6)
    axes = [np.arange(size, dtype=float) for size in shape]
    x, y, z = np.meshgrid(*axes, indexing="ij")
    gaussian = np.exp(-((x - 2.0) ** 2 + (y - 1.5) ** 2 + (z - 2.5) ** 2) / 2.0)
    rho_a = 0.4 + 0.01 * x
    rho_b = 0.2 + 0.02 * y
    delta_expected = 0.03 * gaussian
    rho_ab = rho_a + rho_b + delta_expected
    source_ids = [
        _register_cube(project, tmp_path / "incoming-ab", "complex.cube", rho_ab),
        _register_cube(project, tmp_path / "incoming-a", "fragment-a.cube", rho_a),
        _register_cube(project, tmp_path / "incoming-b", "fragment-b.cube", rho_b),
    ]

    result = run_dft_operation(
        "dft.cube.cdd",
        project_root=project,
        artifact_ids=source_ids,
        axis="z",
        tolerance=1.0e-8,
    )

    assert result["status"] == "completed"
    outputs = {Path(item["relative_path"]).name: item for item in result["output_artifacts"]}
    cube_path = project / outputs["cdd.cube"]["relative_path"]
    csv_path = project / outputs["cdd_planar_average.csv"]["relative_path"]
    summary_path = project / outputs["cdd_summary.json"]["relative_path"]
    round_trip = parse_cube_file(cube_path, field_role="electron_density_difference")
    np.testing.assert_allclose(round_trip.values, delta_expected, rtol=0.0, atol=2.0e-14)

    grid_vectors = np.asarray(round_trip.metadata["voxel_vectors_angstrom"], dtype=float)
    plane_area = float(np.linalg.norm(np.cross(grid_vectors[0], grid_vectors[1])))
    normal = np.cross(grid_vectors[0], grid_vectors[1])
    normal /= np.linalg.norm(normal)
    plane_spacing = abs(float(np.dot(grid_vectors[2], normal)))
    expected_plane_integral = np.sum(delta_expected, axis=(0, 1)) * plane_area
    expected_cumulative = np.cumsum(expected_plane_integral * plane_spacing)
    with csv_path.open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == shape[2]
    np.testing.assert_allclose(
        [float(row["planar_avg_e_per_angstrom"]) for row in rows],
        expected_plane_integral,
        rtol=0.0,
        atol=1.0e-9,
    )
    np.testing.assert_allclose(
        [float(row["cumulative_charge_transfer_e"]) for row in rows],
        expected_cumulative,
        rtol=0.0,
        atol=1.0e-13,
    )

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["grid_validation"]["compatible"] is True
    assert summary["net_integral_residual_e"] == pytest.approx(abs(float(delta_expected.sum())))
    assert summary["derived_file_sha256"]["cdd.cube"]
    assert summary["derived_file_sha256"]["cdd_planar_average.csv"]
    for descriptor in outputs.values():
        assert set(descriptor["artifact"]["parent_artifact_ids"]) == set(source_ids)
        assert descriptor["sha256"]


@pytest.mark.parametrize("mismatch", ["origin", "voxel_dimensions", "cell_vectors"])
def test_cdd_fails_closed_for_cube_grid_mismatch(tmp_path: Path, mismatch: str):
    project = tmp_path / "project"
    shape = (3, 3, 3)
    values = np.ones(shape, dtype=float)
    origin = (0.0, 0.0, 0.0)
    mismatch_values = values
    mismatch_vectors = np.eye(3)
    if mismatch == "origin":
        origin = (0.01, 0.0, 0.0)
    elif mismatch == "voxel_dimensions":
        mismatch_values = np.ones((4, 3, 3), dtype=float)
    else:
        mismatch_vectors = np.diag([1.01, 1.0, 1.0])
    ids = [
        _register_cube(project, tmp_path / "ab", "ab.cube", values),
        _register_cube(project, tmp_path / "a", "a.cube", mismatch_values, origin_angstrom=origin,
                       vectors_angstrom=mismatch_vectors),
        _register_cube(project, tmp_path / "b", "b.cube", values),
    ]
    with pytest.raises(ValueError, match="Cube grids are not exactly compatible"):
        run_dft_operation("dft.cube.cdd", project_root=project, artifact_ids=ids)


def test_bader_density_gate_rejects_tot_density_and_accepts_valence_matched_e_density(tmp_path: Path):
    project = tmp_path / "project"
    zero = np.zeros((2, 2, 2), dtype=float)
    total_id = _register_cube(
        project, tmp_path / "net", "TOT_DENSITY_CUBE.cube", zero,
        quantity="total_charge_density",
    )
    with pytest.raises(ValueError, match="TOT_DENSITY_CUBE/total_charge_density"):
        validate_bader_density_artifact(
            project,
            total_id,
            {"expected_valence_electrons": 8.0},
        )
    mislabeled_total_id = _register_cube(
        project, tmp_path / "tot-marker", "TOT_DENSITY.cube", zero,
        quantity="electron_density",
    )
    with pytest.raises(ValueError, match="TOT_DENSITY_CUBE/total_charge_density"):
        validate_bader_density_artifact(
            project,
            mislabeled_total_id,
            {"expected_valence_electrons": 8.0},
        )

    electron_density = np.ones((2, 2, 2), dtype=float)
    density_id = _register_cube(
        project, tmp_path / "density", "E_DENSITY_CUBE.cube", electron_density,
    )
    gate = validate_bader_density_artifact(
        project,
        density_id,
        {
            "expected_valence_electrons": 8.0,
            "electron_count_relative_tolerance": 0.02,
        },
    )
    assert gate["status"] == "passed"
    assert gate["integrated_electrons"] == pytest.approx(8.0)
    assert gate["relative_error"] == pytest.approx(0.0, abs=3.0e-9)


def test_bader_density_gate_rejects_near_zero_electron_integral(tmp_path: Path):
    project = tmp_path / "project"
    density_id = _register_cube(
        project,
        tmp_path / "density",
        "density.cube",
        np.full((2, 2, 2), 1.0e-15),
    )
    with pytest.raises(ValueError, match="approximately zero"):
        validate_bader_density_artifact(
            project,
            density_id,
            {"expected_valence_electrons": 8.0},
        )



def test_cdd_cube_retains_source_density_unit_while_integrals_use_angstrom_units(tmp_path: Path):
    project = tmp_path / "project"
    axes = [np.arange(3, dtype=float) for _ in range(3)]
    x, y, z = np.meshgrid(*axes, indexing="ij")
    rho_a = np.zeros((3, 3, 3), dtype=float)
    rho_b = np.zeros((3, 3, 3), dtype=float)
    delta_raw = 0.02 * np.exp(-((x - 1.0) ** 2 + (y - 1.0) ** 2 + (z - 1.0) ** 2))
    rho_ab = delta_raw.copy()
    ids = [
        _register_cube(project, tmp_path / "ab-bohr", "ab.cube", rho_ab, field_unit="e/bohr^3"),
        _register_cube(project, tmp_path / "a-bohr", "a.cube", rho_a, field_unit="e/bohr^3"),
        _register_cube(project, tmp_path / "b-bohr", "b.cube", rho_b, field_unit="e/bohr^3"),
    ]
    result = run_dft_operation(
        "dft.cube.cdd",
        project_root=project,
        artifact_ids=ids,
        axis="z",
    )
    outputs = {Path(item["relative_path"]).name: item for item in result["output_artifacts"]}
    cube_path = project / outputs["cdd.cube"]["relative_path"]
    csv_path = project / outputs["cdd_planar_average.csv"]["relative_path"]
    parsed = parse_cube_file(cube_path, field_role="electron_density_difference")
    np.testing.assert_allclose(parsed.values, delta_raw, rtol=0.0, atol=2.0e-14)
    assert result["result"]["cube_output_density_unit"] == "e/bohr^3"

    scale = 1.0 / (BOHR_TO_ANGSTROM ** 3)
    expected_plane_integral = np.sum(delta_raw * scale, axis=(0, 1))
    with csv_path.open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    np.testing.assert_allclose(
        [float(row["planar_avg_e_per_angstrom"]) for row in rows],
        expected_plane_integral,
        rtol=0.0,
        atol=1.0e-9,
    )

def test_spin_resolved_d_band_centers_match_analytic_weighted_centers(tmp_path: Path, monkeypatch):
    import data_analysis.dft_pdos_plot as pdos_plot

    monkeypatch.setattr(
        pdos_plot,
        "_resolve_calculation_family",
        lambda *_args, **_kwargs: (
            "ground_state_dft",
            {"evidence_type": "synthetic_test_fixture", "calculation_family": "ground_state_dft"},
            None,
        ),
    )
    project = tmp_path / "project"
    alpha_id = _register_pdos(
        project,
        tmp_path / "alpha",
        "ALPHA-synthetic.pdos",
        "1 -2.000000 1.000000 0.0 0.0 1.0\n"
        "2  0.500000 0.000000 0.0 0.0 3.0\n",
        spin="alpha",
        group_label="metal",
        scope={"role": "metal_atom_group", "kind_name": "M"},
    )
    beta_id = _register_pdos(
        project,
        tmp_path / "beta",
        "BETA-synthetic.pdos",
        "1 -1.000000 1.000000 0.0 0.0 2.0\n"
        "2  1.000000 0.000000 0.0 0.0 2.0\n",
        spin="beta",
        group_label="metal",
        scope={"role": "metal_atom_group", "kind_name": "M"},
    )

    result = run_dft_operation(
        "dft.pdos.d_band_center",
        project_root=project,
        artifact_ids=[alpha_id, beta_id],
        sigma_ev=0.1,
        grid_step_ev=0.001,
        group_label="metal",
        scope={"role": "metal_atom_group"},
    )
    values = result["result"]
    assert values["d_band_center_alpha_ev"] == pytest.approx(-0.125, abs=1.0e-3)
    assert values["d_band_center_beta_ev"] == pytest.approx(0.0, abs=1.0e-3)
    assert values["d_band_center_total_ev"] == pytest.approx(-0.0625, abs=1.0e-3)
    assert values["d_band_width_alpha_ev"] is not None
    assert values["d_band_occupation_alpha_e"] == pytest.approx(1.0)
    assert values["d_band_occupation_beta_e"] == pytest.approx(2.0)
    outputs = {Path(item["relative_path"]).name: item for item in result["output_artifacts"]}
    assert {"pdos_broadened.csv", "d_band_center.json"} == set(outputs)
    for descriptor in outputs.values():
        assert set(descriptor["artifact"]["parent_artifact_ids"]) >= {alpha_id, beta_id}
        assert descriptor["sha256"]



def test_multiwfn_open_shell_primary_table_ignores_appended_mixed_table():
    from data_analysis.dft_electronic_properties import parse_multiwfn_bond_order_output

    output = """
Primary open-shell bond-order table
Atom pair                 Alpha       Beta        Total
1 (C) 2 (H) Alpha: 0.410 Beta: 0.190 Total: 0.600
2 (H) 3 (C) Alpha: 0.220 Beta: 0.180 Total: 0.400

mixed alpha&beta
Atom pair                 Bond order
1 (C) 2 (H) 0.731
2 (H) 3 (C) 0.512
"""
    rows = parse_multiwfn_bond_order_output(output)
    assert len(rows) == 2
    assert rows[0]["atom_i"] == 1 and rows[0]["atom_j"] == 2
    assert rows[0]["bond_order"] == pytest.approx(0.600)
    assert rows[0]["alpha_bond_order"] == pytest.approx(0.410)
    assert rows[0]["beta_bond_order"] == pytest.approx(0.190)
    assert rows[0]["total_bond_order"] == pytest.approx(0.600)


def test_multiwfn_open_shell_primary_table_still_rejects_internal_conflicts():
    from data_analysis.dft_electronic_properties import parse_multiwfn_bond_order_output

    output = """
1 (C) 2 (H) Alpha: 0.410 Beta: 0.190 Total: 0.600
1 (C) 2 (H) Alpha: 0.420 Beta: 0.190 Total: 0.610
"""
    with pytest.raises(ValueError, match="conflicting duplicate bond pair"):
        parse_multiwfn_bond_order_output(output)
