from __future__ import annotations

import hashlib
import json

import numpy as np
import pytest

pytest.importorskip("ase")

from ase.io.cube import read_cube

from data_analysis.cp2k_cube import read_cube_artifact
from data_analysis.dft_cube_3d import calculate_charge_density_difference, plot_cube_isosurface
from data_analysis.register import register_inputs


def _cube_text(values, atoms, *, counts=(3, 3, 3), vectors=None, loop_order="XYZ"):
    if vectors is None:
        vectors = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    values = np.asarray(values)
    if loop_order == "ZYX":
        counts = tuple(reversed(counts))
        vectors = tuple(reversed(vectors))
        values = values.transpose((2, 1, 0))
    elif loop_order != "XYZ":
        raise ValueError(f"unsupported synthetic loop order: {loop_order}")
    second_comment = (
        "OUTER LOOP: X, MIDDLE LOOP: Y, INNER LOOP: Z"
        if loop_order == "XYZ"
        else "OUTER LOOP: Z, MIDDLE LOOP: Y, INNER LOOP: X"
    )
    lines = [
        "synthetic electron density; redistributable fixture",
        second_comment,
        f"{len(atoms)} 0.0 0.0 0.0",
    ]
    for count, vector in zip(counts, vectors):
        lines.append(f"{count} {vector[0]} {vector[1]} {vector[2]}")
    for number, position in atoms:
        lines.append(f"{number} 0.0 {position[0]} {position[1]} {position[2]}")
    flat = np.asarray(values, dtype=float).ravel(order="C")
    lines.extend(
        " ".join(f"{value:.12e}" for value in flat[offset:offset + 6])
        for offset in range(0, flat.size, 6)
    )
    return "\n".join(lines) + "\n"


def _read_density(project, incoming, name, values, atoms, *, counts=(3, 3, 3), vectors=None, unit="e/bohr^3", explicit=True, loop_order="XYZ"):
    incoming.mkdir(parents=True, exist_ok=True)
    source = incoming / f"{name}.cube"
    source.write_text(
        _cube_text(values, atoms, counts=counts, vectors=vectors, loop_order=loop_order),
        encoding="ascii",
    )
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    registered = register_inputs(project, source, source_class="computational_output")
    source_id = registered["artifact_ids"][0]
    kwargs = {}
    if explicit:
        kwargs = {
            "field_role": "electron_density",
            "field_name": "electron_density",
            "field_unit": unit,
        }
    result = read_cube_artifact(project, source_id, **kwargs)
    assert result["status"] == "parsed"
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    return {
        "source_id": source_id,
        "volume_id": result["data"]["volume_artifact_id"],
        "metadata_id": result["data"]["metadata_artifact_id"],
        "result": result,
    }


def _context():
    return {
        "engine": "CP2K",
        "functional": "PBE",
        "basis_set": "DZVP-MOLOPT-SR",
        "pseudopotential": "GTH-PBE",
        "charge_spin": "charge=0; multiplicity=1",
        "density_type": "electron_density",
        "density_definition": "TOTAL_DENSITY",
        "geometry_policy": "frozen_AB_geometry",
        "fragment_basis_policy": "ghost_basis_on_absent_fragment",
        "grid_policy": "same_grid",
        "attestation": "Synthetic fixture: the three densities use the same declared settings and shared grid.",
    }


def _inputs(tmp_path, *, counts=(3, 3, 3), explicit=True, unit="e/bohr^3"):
    project = tmp_path / "project"
    project.mkdir()
    shape = counts
    base = np.linspace(-1.0, 1.0, int(np.prod(shape))).reshape(shape)
    rho_a = np.full(shape, 1.0)
    rho_b = np.full(shape, 1.0)
    rho_ab = rho_a + rho_b + base
    atom_a = [(1, (0.5, 0.5, 0.5))]
    atom_b = [(8, (1.5, 1.5, 1.5))]
    atom_ab = atom_a + atom_b
    ab = _read_density(project, tmp_path / "incoming-ab", "ab", rho_ab, atom_ab, counts=counts, unit=unit, explicit=explicit)
    a = _read_density(project, tmp_path / "incoming-a", "a", rho_a, atom_a, counts=counts, unit=unit, explicit=explicit)
    # Use a distinct but physically equivalent source loop annotation; the stored NPY must remain XYZ.
    b = _read_density(
        project, tmp_path / "incoming-b", "b", rho_b, atom_b,
        counts=counts, unit=unit, explicit=explicit, loop_order="ZYX",
    )
    return project, ab, a, b, base


def _calculate(project, ab, a, b, **overrides):
    kwargs = {
        "project_root": project,
        "ab_volume_artifact_id": ab["volume_id"],
        "ab_metadata_artifact_id": ab["metadata_id"],
        "a_volume_artifact_id": a["volume_id"],
        "a_metadata_artifact_id": a["metadata_id"],
        "b_volume_artifact_id": b["volume_id"],
        "b_metadata_artifact_id": b["metadata_id"],
        "calculation_context": _context(),
    }
    kwargs.update(overrides)
    return calculate_charge_density_difference(**kwargs)


def test_cube_3d_isosurface_writes_offline_html_and_sampling_metadata(tmp_path):
    pytest.importorskip("plotly")
    project, ab, a, b, _ = _inputs(tmp_path)
    difference = _calculate(project, ab, a, b)
    volume_id = difference["output_artifacts"]["volume"]["artifact_id"]
    metadata_id = difference["output_artifacts"]["metadata"]["artifact_id"]

    plotted = plot_cube_isosurface(project, volume_id, metadata_id, iso_value=0.5, max_render_points=1000)
    html_path = project / plotted["output_artifacts"]["html"]["relative_path"]
    assert html_path.is_file()
    html = html_path.read_text(encoding="utf-8")
    assert "<html" in html.lower()
    assert "plotly.js" in html.lower()
    assert "Electron accumulation" in html
    assert "Electron depletion" in html

    render_meta_path = project / plotted["output_artifacts"]["metadata"]["relative_path"]
    render_meta = json.loads(render_meta_path.read_text(encoding="utf-8"))
    assert render_meta["geometry"]["source_shape"] == [3, 3, 3]
    assert render_meta["geometry"]["display_point_count"] <= 1000
    assert render_meta["scientific_qc_status"] == "not_assessed"


def test_cube_3d_preserves_skewed_voxel_geometry(tmp_path):
    pytest.importorskip("plotly")
    project = tmp_path / "project"
    project.mkdir()
    values = np.arange(27, dtype=float).reshape((3, 3, 3))
    vectors = ((1.0, 0.0, 0.0), (0.2, 1.0, 0.0), (0.1, -0.15, 1.0))
    source = _read_density(
        project, tmp_path / "incoming", "skewed",
        values, [(29, (0.5, 0.5, 0.5))],
        vectors=vectors,
        explicit=False,
    )
    plotted = plot_cube_isosurface(
        project, source["volume_id"], source["metadata_id"],
        iso_value=10.0, max_render_points=1000,
    )
    render_meta_path = project / plotted["output_artifacts"]["metadata"]["relative_path"]
    render_meta = json.loads(render_meta_path.read_text(encoding="utf-8"))
    expected_vectors = np.asarray(vectors) * 0.529177210903
    np.testing.assert_allclose(
        render_meta["geometry"]["voxel_vectors_angstrom"],
        expected_vectors,
        rtol=0,
        atol=1e-10,
    )
    assert render_meta["field"]["identity_basis"] == "unknown"


def test_charge_density_difference_persists_reusable_npy_and_vesta_cube(tmp_path):
    project, ab, a, b, expected = _inputs(tmp_path)
    result = _calculate(project, ab, a, b)

    assert result["status"] == "completed"
    outputs = result["output_artifacts"]
    values_path = project / outputs["volume"]["relative_path"]
    cube_path = project / outputs["cube"]["relative_path"]
    metadata_path = project / outputs["metadata"]["relative_path"]
    actual = np.load(values_path, allow_pickle=False)
    np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-12)
    assert cube_path.is_file() and metadata_path.is_file()

    with cube_path.open("r", encoding="ascii") as stream:
        cube_payload = read_cube(stream, read_data=True)
    np.testing.assert_allclose(cube_payload["data"], expected, rtol=2e-6, atol=1e-8)
    assert list(cube_payload["data"].shape) == [3, 3, 3]

    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert metadata["formula"] == "delta_rho = rho_AB - rho_A - rho_B"
    assert metadata["field"]["role"] == "electron_density_difference"
    assert metadata["storage"]["volume_artifact_id"] == outputs["volume"]["artifact_id"]
    assert metadata["storage"]["cube_artifact_id"] == outputs["cube"]["artifact_id"]
    assert metadata["integrated_electron_count_difference"] == pytest.approx(float(np.sum(expected)), abs=1e-8)
    assert metadata["calculation_context"]["attestation_basis"] == "caller_supplied_not_independently_verified"
    assert metadata["scientific_qc_status"] == "not_assessed"
    assert outputs["cube"]["artifact"]["parent_artifact_ids"]


def test_charge_density_difference_rejects_shape_mismatch_without_resampling(tmp_path):
    project, ab, a, b, _ = _inputs(tmp_path)
    source = tmp_path / "different-grid" / "b-different-grid.cube"
    source.parent.mkdir(parents=True)
    source.write_text(
        _cube_text(np.full((4, 3, 3), 1.0), [(8, (1.5, 1.5, 1.5))], counts=(4, 3, 3)),
        encoding="ascii",
    )
    registered = register_inputs(project, source, source_class="computational_output")
    read_result = read_cube_artifact(
        project, registered["artifact_ids"][0],
        field_role="electron_density", field_name="electron_density", field_unit="e/bohr^3",
    )
    different_b = {
        "volume_id": read_result["data"]["volume_artifact_id"],
        "metadata_id": read_result["data"]["metadata_artifact_id"],
    }
    with pytest.raises(ValueError, match="grid shape does not match"):
        _calculate(project, ab, a, different_b)


def test_charge_density_difference_rejects_unknown_field_identity(tmp_path):
    project, ab, a, b, _ = _inputs(tmp_path, explicit=False)
    with pytest.raises(ValueError, match="explicitly identified as electron_density"):
        _calculate(project, ab, a, b)


def test_charge_density_difference_rejects_unit_mismatch(tmp_path):
    project, ab, a, _b, _ = _inputs(tmp_path)
    different_b = _read_density(
        project, tmp_path / "incoming-b-unit", "b-unit",
        np.full((3, 3, 3), 1.0), [(8, (1.5, 1.5, 1.5))], unit="e/angstrom^3",
    )
    with pytest.raises(ValueError, match="density unit does not exactly match"):
        _calculate(project, ab, a, different_b)


def test_charge_density_difference_rejects_fragment_geometry_mismatch(tmp_path):
    project, ab, a, _, _ = _inputs(tmp_path)
    moved_b = _read_density(
        project, tmp_path / "incoming-b-moved", "b-moved",
        np.full((3, 3, 3), 1.0), [(8, (1.7, 1.5, 1.5))],
    )
    with pytest.raises(ValueError, match="not uniquely matched"):
        _calculate(project, ab, a, moved_b)


def test_charge_density_difference_requires_calculation_context_attestation(tmp_path):
    project, ab, a, b, _ = _inputs(tmp_path)
    context = _context()
    context.pop("functional")
    with pytest.raises(ValueError, match="missing required caller attestations"):
        _calculate(project, ab, a, b, calculation_context=context)
