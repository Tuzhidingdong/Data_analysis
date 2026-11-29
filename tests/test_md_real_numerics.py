from __future__ import annotations

from pathlib import Path

import pytest

from data_analysis import md_operations
from data_analysis.register import register_inputs


ORTHOGONAL_CELL = [
    [12.0, 0.0, 0.0],
    [0.0, 12.0, 0.0],
    [0.0, 0.0, 12.0],
]
CELL_DIMENSIONS = [12.0, 12.0, 12.0, 90.0, 90.0, 90.0]


def _write_registered_extxyz(tmp_path: Path, frames, cell=ORTHOGONAL_CELL):
    pytest.importorskip("ase")
    from ase import Atoms
    from ase.io import write

    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir(parents=True)
    source = incoming / "trajectory.extxyz"
    atoms = [
        Atoms(
            symbols=["H"] * len(positions),
            positions=positions,
            cell=cell,
            pbc=[True, True, True],
        )
        for positions in frames
    ]
    write(str(source), atoms, format="extxyz")
    manifest = register_inputs(project, source, source_class="computational_output")
    return project, manifest["artifact_ids"][0], frames


def _base_parameters(artifact_id: str) -> dict:
    return {
        "trajectory_artifact_id": artifact_id,
        "trajectory_role": "positions",
        "topology_mode": "xyz_atom_labels",
        "position_unit": "angstrom",
        "cell_mode": "constant",
        "cell_dimensions_angstrom": list(CELL_DIMENSIONS),
        "pbc": [True, True, True],
        "generate_plot": False,
    }


def _mdanalysis_xyz_frames(project: Path, artifact_id: str):
    """Read back the exact float32 coordinates consumed by the production XYZ path."""
    pytest.importorskip("MDAnalysis")
    import numpy as np
    import MDAnalysis as mda

    trajectory_path = md_operations.resolve_artifact_path(project, artifact_id)
    universe = mda.Universe(str(trajectory_path), format="XYZ", dt=1.0)
    return [
        np.asarray(timestep.positions, dtype=float).copy()
        for timestep in universe.trajectory
    ]


def _reference_rdf(
    frames, indices_a, indices_b, *, nbins, radial_range, exclude_self,
    cell=ORTHOGONAL_CELL, volume=12.0**3, include_details=False,
):
    """Independent ASE minimum-image histogram using the coordinates actually read by MDAnalysis."""
    import numpy as np
    from ase.geometry import find_mic

    r_min, r_max = radial_range
    edges = np.linspace(r_min, r_max, nbins + 1)
    counts = np.zeros(nbins, dtype=float)
    frame_details = []
    for frame_index, frame in enumerate(frames):
        distances = []
        kept_pairs = []
        excluded_pairs = []
        for index_a in indices_a:
            for index_b in indices_b:
                if exclude_self and index_a == index_b:
                    excluded_pairs.append([int(index_a), int(index_b)])
                    continue
                displacement = np.asarray(frame[index_a], dtype=float) - np.asarray(
                    frame[index_b], dtype=float
                )
                _, minimum_image_distance = find_mic(
                    displacement, cell=cell, pbc=True
                )
                distance = float(minimum_image_distance)
                distances.append(distance)
                one_pair_counts = np.histogram([distance], bins=edges)[0]
                bin_index = (
                    int(np.flatnonzero(one_pair_counts)[0])
                    if np.any(one_pair_counts)
                    else None
                )
                kept_pairs.append({
                    "a_index": int(index_a),
                    "b_index": int(index_b),
                    "distance_angstrom": distance,
                    "bin_index": bin_index,
                })
        frame_counts = np.histogram(distances, bins=edges)[0]
        counts += frame_counts
        frame_details.append({
            "frame_index": frame_index,
            "kept_pairs": kept_pairs,
            "excluded_pairs": excluded_pairs,
            "bin_counts": frame_counts.astype(int).tolist(),
        })

    n_pairs = len(indices_a) * len(indices_b)
    if exclude_self:
        n_pairs -= len(indices_a)
    shell_volumes = (4.0 / 3.0) * np.pi * np.diff(edges**3)
    normalization_denominator = len(frames) * shell_volumes * (n_pairs / volume)
    rdf = counts / normalization_denominator
    result = (0.5 * (edges[:-1] + edges[1:]), rdf)
    if include_details:
        return (*result, {
            "frames": frame_details,
            "aggregate_bin_counts": counts.astype(int).tolist(),
            "normalization_pair_count_per_frame": n_pairs,
            "shell_volumes_angstrom3": shell_volumes.tolist(),
            "normalization_denominator_per_bin": normalization_denominator.tolist(),
        })
    return result


def _rdf_run(project: Path, artifact_id: str, selection_a: str, selection_b: str):
    parameters = _base_parameters(artifact_id)
    parameters.update({
        "selection_a": selection_a,
        "selection_b": selection_b,
        "range_angstrom": [0.0, 6.0],
        "nbins": 6,
    })
    return md_operations.run_md_operation(
        project_root=project,
        operation_id="md.rdf",
        input_artifact_ids=[artifact_id],
        parameters=parameters,
    )


def test_real_mdanalysis_interrdf_matches_independent_minimum_image_reference(tmp_path: Path):
    pytest.importorskip("ase")
    pytest.importorskip("MDAnalysis")
    import numpy as np

    frames = [
        [[0.5, 1.0, 1.0], [11.3, 1.0, 1.0]],
        [[1.0, 1.0, 1.0], [3.2, 1.0, 1.0]],
        [[2.0, 1.0, 1.0], [6.4, 1.0, 1.0]],
    ]
    project, artifact_id, _ = _write_registered_extxyz(tmp_path, frames)

    result = _rdf_run(project, artifact_id, "index 0", "index 1")

    parsed_frames = _mdanalysis_xyz_frames(project, artifact_id)
    expected_bins, expected_rdf = _reference_rdf(
        parsed_frames, [0], [1], nbins=6, radial_range=[0.0, 6.0], exclude_self=False
    )
    assert result["status"] == "completed"
    assert result["result"]["self_pair_policy"] == "no_shared_atom_pairs"
    np.testing.assert_allclose(result["result"]["distance_angstrom"], expected_bins, rtol=0, atol=1e-12)
    np.testing.assert_allclose(result["result"]["rdf"], expected_rdf, rtol=1e-6, atol=1e-10)
    assert result["analysis_run_record"]["qc_status"] == "not_assessed"


def test_real_mdanalysis_interrdf_identical_selection_excludes_self_pairs(tmp_path: Path):
    pytest.importorskip("ase")
    pytest.importorskip("MDAnalysis")
    import numpy as np

    frames = [
        [[1.0, 1.0, 1.0], [3.0, 1.0, 1.0], [6.0, 1.0, 1.0]],
        [[1.1, 1.0, 1.0], [3.1, 1.0, 1.0], [6.1, 1.0, 1.0]],
    ]
    project, artifact_id, _ = _write_registered_extxyz(tmp_path, frames)

    result = _rdf_run(project, artifact_id, "all", "all")

    parsed_frames = _mdanalysis_xyz_frames(project, artifact_id)
    # The source arrays are float64, but MDAnalysis XYZReader stores timestep positions
    # as float32. The two near-edge pairs therefore cross histogram boundaries differently:
    # float64 3.1-1.1 is exactly 2.0 while float32 is just below 2.0; float64 6.1-3.1
    # is just below 3.0 while the float32 reader values subtract to 3.0.
    assert float(frames[1][1][0] - frames[1][0][0]) == pytest.approx(2.0)
    assert float(parsed_frames[1][1, 0] - parsed_frames[1][0, 0]) < 2.0
    assert float(frames[1][2][0] - frames[1][1][0]) < 3.0
    assert float(parsed_frames[1][2, 0] - parsed_frames[1][1, 0]) >= 3.0
    expected_bins, expected_rdf, reference = _reference_rdf(
        parsed_frames, [0, 1, 2], [0, 1, 2],
        nbins=6, radial_range=[0.0, 6.0], exclude_self=True,
        include_details=True,
    )
    expected_excluded_pairs = [[0, 0], [1, 1], [2, 2]]
    expected_kept_pairs = [(0, 1), (0, 2), (1, 0), (1, 2), (2, 0), (2, 1)]
    expected_pair_bin_indices = [
        [2, 5, 2, 3, 5, 3],
        [1, 4, 1, 3, 4, 3],
    ]
    for frame, expected_bins_for_frame in zip(
        reference["frames"], expected_pair_bin_indices
    ):
        # Exactly the three diagonal self-pairs are excluded; all six ordered
        # off-diagonal pairs remain in the independent reference.
        assert frame["excluded_pairs"] == expected_excluded_pairs
        assert len(frame["excluded_pairs"]) == 3
        assert [
            (pair["a_index"], pair["b_index"]) for pair in frame["kept_pairs"]
        ] == expected_kept_pairs
        assert len(frame["kept_pairs"]) == 6
        # Every ordered pair is assigned independently from its ASE minimum-image
        # distance and the explicit [0, 6] Å / 1 Å bin edges.
        assert [pair["bin_index"] for pair in frame["kept_pairs"]] == (
            expected_bins_for_frame
        )

    frame0_pairs = reference["frames"][0]["kept_pairs"]
    frame1_pairs = reference["frames"][1]["kept_pairs"]
    # Frame 0 has exactly representable 2, 3 and 5 Å distances, so those
    # values fall in bins 2, 3 and 5 respectively (zero-based bin indices).
    assert frame0_pairs[0]["distance_angstrom"] == pytest.approx(2.0, abs=1e-12)
    assert frame0_pairs[3]["distance_angstrom"] == pytest.approx(3.0, abs=1e-12)
    assert frame0_pairs[1]["distance_angstrom"] == pytest.approx(5.0, abs=1e-12)
    # In frame 1, float32 read-back moves 2 Å and 5 Å pairs just below their
    # boundaries (bins 1 and 4); the 3 Å pair is exactly on its left-inclusive
    # edge and remains in bin 3. Reverse ordered pairs are checked as well.
    assert 1.0 < frame1_pairs[0]["distance_angstrom"] < 2.0
    assert 4.0 < frame1_pairs[1]["distance_angstrom"] < 5.0
    assert frame1_pairs[3]["distance_angstrom"] == pytest.approx(3.0, abs=1e-12)
    assert frame1_pairs[2]["bin_index"] == frame1_pairs[0]["bin_index"] == 1
    assert frame1_pairs[4]["bin_index"] == frame1_pairs[1]["bin_index"] == 4
    assert frame1_pairs[5]["bin_index"] == frame1_pairs[3]["bin_index"] == 3

    assert [frame["bin_counts"] for frame in reference["frames"]] == [
        [0, 0, 2, 2, 0, 2],
        [0, 2, 0, 2, 2, 0],
    ]
    assert reference["aggregate_bin_counts"] == [0, 2, 2, 4, 2, 2]
    assert reference["normalization_pair_count_per_frame"] == 6
    normalization = np.asarray(reference["normalization_denominator_per_bin"])
    np.testing.assert_allclose(
        normalization,
        2 * (4.0 / 3.0) * np.pi * np.diff(np.linspace(0.0, 6.0, 7) ** 3) * (6 / 12.0**3),
        rtol=1e-12,
        atol=1e-12,
    )

    assert result["status"] == "completed"
    assert result["result"]["self_pair_policy"] == "exclude_identical_index_pairs"
    assert result["result"]["normalization"] == "MDAnalysis InterRDF norm='rdf'"
    np.testing.assert_allclose(result["result"]["distance_angstrom"], expected_bins, rtol=0, atol=1e-12)
    np.testing.assert_allclose(result["result"]["rdf"], expected_rdf, rtol=1e-6, atol=1e-10)
    np.testing.assert_allclose(
        np.asarray(result["result"]["rdf"]) * normalization,
        reference["aggregate_bin_counts"],
        rtol=1e-6,
        atol=1e-10,
    )
    selection_provenance = result["analysis_run_record"]["md_provenance"][
        "selections_and_atom_mapping"
    ]
    assert selection_provenance["selection_a_atom_indices_zero_based"] == [0, 1, 2]
    assert selection_provenance["selection_b_atom_indices_zero_based"] == [0, 1, 2]
    assert selection_provenance["self_pair_policy"] == "exclude_identical_index_pairs"
    assert result["analysis_run_record"]["qc_status"] == "not_assessed"


def test_real_mdanalysis_interrdf_rejects_partially_overlapping_selections(tmp_path: Path):
    pytest.importorskip("ase")
    pytest.importorskip("MDAnalysis")

    frames = [
        [[1.0, 1.0, 1.0], [3.2, 1.0, 1.0], [6.3, 1.0, 1.0]],
        [[1.1, 1.0, 1.0], [3.3, 1.0, 1.0], [6.4, 1.0, 1.0]],
    ]
    project, artifact_id, _ = _write_registered_extxyz(tmp_path, frames)
    artifact_records_before = sorted(
        path.name for path in (project / "registry" / "artifacts").glob("*.json")
    )
    analysis_runs_before = sorted(
        path.name for path in (project / "registry" / "analysis_runs").glob("*.json")
    )

    result = _rdf_run(project, artifact_id, "index 0 1", "index 1 2")

    assert result["status"] == "blocked"
    assert result["blocker"]["code"] == "OVERLAPPING_RDF_SELECTIONS_UNSUPPORTED"
    assert result["output_artifacts"] == []
    assert result["analysis_run_id"] is None
    assert result["evidence_package_id"] is None
    assert sorted(
        path.name for path in (project / "registry" / "artifacts").glob("*.json")
    ) == artifact_records_before
    assert sorted(
        path.name for path in (project / "registry" / "analysis_runs").glob("*.json")
    ) == analysis_runs_before



def _require_exact_cst_fitter():
    try:
        return md_operations._load_diffusion_fitter()
    except md_operations.MDBlocker as exc:
        pytest.skip(f"exact-pinned CST fitter unavailable: {exc.code}: {exc.message}")


@pytest.mark.parametrize(
    ("dimension", "expected_scale"),
    [(1, 20.0), (2, 10.0), (3, 20.0 / 3.0)],
)
def test_real_pinned_cst_diffusion_fitter_uses_fit_window_dimension_and_units(
    dimension: int, expected_scale: float
):
    import numpy as np

    fitter = _require_exact_cst_fitter()
    times_ps = [float(value) for value in range(10)]
    msd_angstrom2 = [4.0 * value + 2.0 for value in times_ps]
    # These deliberately non-linear endpoint values must be excluded by [0.2, 0.8).
    msd_angstrom2[0] += 500.0
    msd_angstrom2[1] -= 300.0
    msd_angstrom2[8] += 400.0
    msd_angstrom2[9] -= 100.0

    diffusion, fit_r2 = fitter(
        times_ps,
        msd_angstrom2,
        dim=dimension,
        fit_range_fraction=(0.2, 0.8),
    )

    assert diffusion == pytest.approx(expected_scale, rel=1e-12, abs=1e-12)
    assert fit_r2 == pytest.approx(1.0, abs=1e-12)
    assert np.isfinite(diffusion)


def _reference_msd_x(sampled_frames):
    import numpy as np

    positions = np.asarray(sampled_frames, dtype=float)
    values = []
    for lag in range(len(positions)):
        displacements = positions[lag:] - positions[: len(positions) - lag]
        values.append(float(np.mean(displacements[:, :, 0] ** 2)))
    return values


def test_real_mdanalysis_einstein_msd_matches_time_origin_reference_and_stride_units(
    tmp_path: Path
):
    pytest.importorskip("ase")
    pytest.importorskip("MDAnalysis")
    import numpy as np

    _require_exact_cst_fitter()
    frames = [
        [
            [1.0 + 0.2 * frame, 1.0, 1.0],
            [4.0 + 0.35 * frame, 2.0, 1.0],
        ]
        for frame in range(8)
    ]
    project, artifact_id, _ = _write_registered_extxyz(tmp_path, frames)
    parameters = _base_parameters(artifact_id)
    parameters.update({
        "selection": "all",
        "msd_type": "x",
        "time_step_ps": 0.25,
        "coordinates_unwrapped": True,
        "start": 0,
        "stop": 8,
        "step": 2,
        "fit_range_fraction": [0.0, 1.0],
    })

    result = md_operations.run_md_operation(
        project_root=project,
        operation_id="md.msd",
        input_artifact_ids=[artifact_id],
        parameters=parameters,
    )

    sampled_frames = frames[::2]
    expected_msd = _reference_msd_x(sampled_frames)
    assert result["status"] == "completed"
    np.testing.assert_allclose(result["result"]["time_ps"], [0.0, 0.5, 1.0, 1.5], rtol=0, atol=1e-12)
    np.testing.assert_allclose(result["result"]["msd_angstrom2"], expected_msd, rtol=1e-6, atol=1e-10)
    assert result["analysis_run_record"]["md_provenance"]["time_step_ps"] == pytest.approx(0.5)
    assert result["analysis_run_record"]["md_provenance"]["source_frame_time_step_ps"] == pytest.approx(0.25)
    assert result["analysis_run_record"]["md_provenance"]["frame_stride"] == 2
    assert result["analysis_run_record"]["md_provenance"]["diffusion_fit_library"]["source_sha"] == (
        "9fdc9d8010b854fd0a79daf912738150d4044f05"
    )
    assert result["analysis_run_record"]["md_provenance"]["diffusion_fit_library"]["source_verified"] is True
    assert result["result"]["units"] == {
        "time": "ps",
        "msd": "angstrom^2",
        "diffusion_coefficient": "10^-9 m^2/s",
    }
    assert result["analysis_run_record"]["qc_status"] == "not_assessed"

def test_real_mdanalysis_interrdf_matches_ase_reference_for_canonical_triclinic_cell(
    tmp_path: Path
):
    pytest.importorskip("ase")
    pytest.importorskip("MDAnalysis")
    import numpy as np
    from ase.cell import Cell

    cell = Cell.fromcellpar([12.0, 12.0, 12.0, 80.0, 75.0, 70.0])
    frames = [
        cell.cartesian_positions([[0.05, 0.10, 0.10], [0.95, 0.10, 0.10]]).tolist(),
        cell.cartesian_positions([[0.06, 0.10, 0.10], [0.94, 0.10, 0.10]]).tolist(),
        cell.cartesian_positions([[0.07, 0.10, 0.10], [0.93, 0.10, 0.10]]).tolist(),
    ]
    project, artifact_id, _ = _write_registered_extxyz(tmp_path, frames, cell=cell)
    parameters = _base_parameters(artifact_id)
    parameters["cell_dimensions_angstrom"] = [
        float(value) for value in cell.cellpar()
    ]
    parameters.update({
        "selection_a": "index 0",
        "selection_b": "index 1",
        "range_angstrom": [0.0, 4.0],
        "nbins": 4,
    })

    result = md_operations.run_md_operation(
        project_root=project,
        operation_id="md.rdf",
        input_artifact_ids=[artifact_id],
        parameters=parameters,
    )

    parsed_frames = _mdanalysis_xyz_frames(project, artifact_id)
    expected_bins, expected_rdf = _reference_rdf(
        parsed_frames,
        [0],
        [1],
        nbins=4,
        radial_range=[0.0, 4.0],
        exclude_self=False,
        cell=cell,
        volume=float(cell.volume),
    )
    assert result["status"] == "completed"
    np.testing.assert_allclose(result["result"]["distance_angstrom"], expected_bins, rtol=0, atol=1e-12)
    np.testing.assert_allclose(result["result"]["rdf"], expected_rdf, rtol=1e-6, atol=1e-10)

