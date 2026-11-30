from __future__ import annotations

import json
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


def _capture_interrdf_distance_trace(
    project: Path, artifact_id: str, monkeypatch
):
    """Capture the exact pair distances consumed inside InterRDF._single_frame."""
    pytest.importorskip("MDAnalysis")
    import numpy as np
    import MDAnalysis as mda
    import MDAnalysis.analysis.rdf as rdf_module

    trajectory_path = md_operations.resolve_artifact_path(project, artifact_id)
    universe = mda.Universe(str(trajectory_path), format="XYZ", dt=1.0)

    def set_constant_cell(timestep):
        timestep.dimensions = CELL_DIMENSIONS
        return timestep

    universe.trajectory.add_transformations(set_constant_cell)
    group = universe.atoms
    edges = np.linspace(0.0, 6.0, 7)
    frame_records = []
    original_capped_distance = rdf_module.distances.capped_distance

    def sorted_pair_records(pair_indices, distances):
        return sorted(
            [
                {
                    "a_index": int(pair[0]),
                    "b_index": int(pair[1]),
                    "distance_angstrom": float(distance),
                }
                for pair, distance in zip(pair_indices, distances)
            ],
            key=lambda item: (item["a_index"], item["b_index"]),
        )

    def recording_capped_distance(reference, configuration, max_cutoff, **kwargs):
        pairs, distances = original_capped_distance(
            reference, configuration, max_cutoff, **kwargs
        )
        positions = np.asarray(reference).copy()
        pair_records = sorted_pair_records(pairs, distances)
        diagonal_mask = pairs[:, 0] != pairs[:, 1]
        after_exclusion_distances = distances[diagonal_mask]

        cartesian_kwargs = {"box": None}
        if "backend" in kwargs:
            cartesian_kwargs["backend"] = kwargs["backend"]
        cartesian_pairs, cartesian_distances = original_capped_distance(
            reference, configuration, max_cutoff, **cartesian_kwargs
        )
        frame_records.append(
            {
                "frame_index": len(frame_records),
                "positions_dtype": str(positions.dtype),
                "positions": positions.tolist(),
                "positions_repr": [
                    [repr(float(value)) for value in row]
                    for row in positions
                ],
                "box": None if kwargs.get("box") is None else np.asarray(
                    kwargs["box"], dtype=float
                ).tolist(),
                "capped_distance_pairs": pair_records,
                "cartesian_capped_distance_pairs": sorted_pair_records(
                    cartesian_pairs, cartesian_distances
                ),
                "raw_histogram_counts_before_exclusion": np.histogram(
                    distances, bins=edges
                )[0].astype(int).tolist(),
                "histogram_counts_after_diagonal_exclusion": np.histogram(
                    after_exclusion_distances, bins=edges
                )[0].astype(int).tolist(),
                "diagonal_pairs_excluded": sorted(
                    [
                        [int(pair[0]), int(pair[1])]
                        for pair in pairs[~diagonal_mask]
                    ]
                ),
            }
        )
        return pairs, distances

    monkeypatch.setattr(
        rdf_module.distances, "capped_distance", recording_capped_distance
    )
    analysis = rdf_module.InterRDF(
        group,
        group,
        nbins=6,
        range=(0.0, 6.0),
        norm="rdf",
        exclusion_block=(1, 1),
    )
    analysis.run()

    frame_counts = [
        item["histogram_counts_after_diagonal_exclusion"]
        for item in frame_records
    ]
    aggregate_counts = np.sum(np.asarray(frame_counts, dtype=int), axis=0)
    return {
        "mdanalysis_version": str(mda.__version__),
        "numpy_version": str(np.__version__),
        "distance_backend": str(analysis.backend),
        "edges_angstrom": edges.tolist(),
        "frames": frame_records,
        "aggregate_capped_histogram_counts": aggregate_counts.astype(int).tolist(),
        "interrdf_raw_counts": np.asarray(
            analysis.results.count
        ).astype(int).tolist(),
        "interrdf_rdf": np.asarray(
            analysis.results.rdf, dtype=float
        ).tolist(),
        "interrdf_volume_cumulative_angstrom3": float(
            analysis.results.volume_cum
        ),
    }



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
    np.testing.assert_allclose(
        result["result"]["distance_angstrom"], expected_bins, rtol=0, atol=1e-12
    )
    np.testing.assert_allclose(result["result"]["rdf"], expected_rdf, rtol=1e-6, atol=1e-10)
    assert result["analysis_run_record"]["qc_status"] == "not_assessed"


def test_real_mdanalysis_interrdf_identical_selection_excludes_self_pairs(tmp_path: Path):
    pytest.importorskip("ase")
    pytest.importorskip("MDAnalysis")
    import numpy as np

    # All pair distances are at least 0.25 Å from integer histogram edges.
    # This keeps the primary numerical oracle independent of library-specific
    # near-edge distance-kernel precision while retaining the self-pair contract.
    frames = [
        [[1.0, 1.0, 1.0], [3.25, 1.0, 1.0], [6.5, 1.0, 1.0]],
        [[1.1, 1.0, 1.0], [3.35, 1.0, 1.0], [6.6, 1.0, 1.0]],
    ]
    project, artifact_id, _ = _write_registered_extxyz(tmp_path, frames)

    result = _rdf_run(project, artifact_id, "all", "all")

    parsed_frames = _mdanalysis_xyz_frames(project, artifact_id)
    expected_bins, expected_rdf, reference = _reference_rdf(
        parsed_frames, [0, 1, 2], [0, 1, 2],
        nbins=6, radial_range=[0.0, 6.0], exclude_self=True,
        include_details=True,
    )
    # MDAnalysis capped_distance returns index pairs as tuples; the JSON trace
    # representation below intentionally remains list-of-lists.
    expected_excluded_pair_tuples = [(0, 0), (1, 1), (2, 2)]
    expected_excluded_pairs = [[0, 0], [1, 1], [2, 2]]
    expected_kept_pairs = [(0, 1), (0, 2), (1, 0), (1, 2), (2, 0), (2, 1)]
    expected_pair_bin_indices = [
        [2, 5, 2, 3, 5, 3],
        [2, 5, 2, 3, 5, 3],
    ]
    for frame, expected_bins_for_frame in zip(
        reference["frames"], expected_pair_bin_indices
    ):
        assert frame["excluded_pairs"] == expected_excluded_pairs
        assert len(frame["excluded_pairs"]) == 3
        assert [
            (pair["a_index"], pair["b_index"]) for pair in frame["kept_pairs"]
        ] == expected_kept_pairs
        assert len(frame["kept_pairs"]) == 6
        assert [pair["bin_index"] for pair in frame["kept_pairs"]] == (
            expected_bins_for_frame
        )
        assert min(
            min(abs(pair["distance_angstrom"] - edge) for edge in np.linspace(0.0, 6.0, 7))
            for pair in frame["kept_pairs"]
        ) > 0.2

    assert [frame["bin_counts"] for frame in reference["frames"]] == [
        [0, 0, 2, 2, 0, 2],
        [0, 0, 2, 2, 0, 2],
    ]
    assert reference["aggregate_bin_counts"] == [0, 0, 4, 4, 0, 4]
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


def test_real_mdanalysis_interrdf_near_edge_precision_is_characterized_against_ase(
    tmp_path: Path, monkeypatch
):
    pytest.importorskip("ase")
    pytest.importorskip("MDAnalysis")
    import numpy as np

    # These are the original A2 coordinates. Keep this deliberately near-edge
    # fixture separate from the primary numerical-conformance fixture.
    frames = [
        [[1.0, 1.0, 1.0], [3.0, 1.0, 1.0], [6.0, 1.0, 1.0]],
        [[1.1, 1.0, 1.0], [3.1, 1.0, 1.0], [6.1, 1.0, 1.0]],
    ]
    project, artifact_id, _ = _write_registered_extxyz(tmp_path, frames)

    result = _rdf_run(project, artifact_id, "all", "all")
    parsed_frames = _mdanalysis_xyz_frames(project, artifact_id)
    _, expected_rdf, reference = _reference_rdf(
        parsed_frames, [0, 1, 2], [0, 1, 2],
        nbins=6, radial_range=[0.0, 6.0], exclude_self=True,
        include_details=True,
    )
    trace = _capture_interrdf_distance_trace(project, artifact_id, monkeypatch)
    print("A3_NEAR_EDGE_TRACE=" + json.dumps(trace, sort_keys=True))
    print("A3_NEAR_EDGE_ASE_REFERENCE=" + json.dumps(reference, sort_keys=True))

    expected_excluded_pairs = [[0, 0], [1, 1], [2, 2]]
    expected_kept_pairs = [(0, 1), (0, 2), (1, 0), (1, 2), (2, 0), (2, 1)]
    for frame in trace["frames"]:
        actual_pairs = [
            (item["a_index"], item["b_index"])
            for item in frame["capped_distance_pairs"]
        ]
        assert [pair for pair in actual_pairs if pair[0] == pair[1]] == (
            expected_excluded_pair_tuples
        )
        assert [pair for pair in actual_pairs if pair[0] != pair[1]] == (
            expected_kept_pairs
        )
        assert frame["positions_dtype"] == "float32"

    frame1_mda_pairs = {
        (item["a_index"], item["b_index"]): item["distance_angstrom"]
        for item in trace["frames"][1]["capped_distance_pairs"]
    }
    frame1_cartesian_pairs = {
        (item["a_index"], item["b_index"]): item["distance_angstrom"]
        for item in trace["frames"][1]["cartesian_capped_distance_pairs"]
    }
    frame1_ase_pairs = {
        (item["a_index"], item["b_index"]): item["distance_angstrom"]
        for item in reference["frames"][1]["kept_pairs"]
    }
    # The (0,2)/(2,0) pair is just below 5 Å under the independent double-
    # precision ASE calculation but just above 5 Å from the MDAnalysis kernel.
    # The two methods therefore intentionally occupy different bins at this edge.
    for pair in ((0, 2), (2, 0)):
        mda_distance = frame1_mda_pairs[pair]
        cartesian_distance = frame1_cartesian_pairs[pair]
        ase_distance = frame1_ase_pairs[pair]
        assert mda_distance == pytest.approx(
            5.000000149011612, rel=0, abs=1e-10
        ), trace
        assert cartesian_distance == pytest.approx(
            5.0, rel=0, abs=1e-12
        ), trace
        assert ase_distance == pytest.approx(
            4.9999998807907104, rel=0, abs=1e-10
        ), reference
        mda_bin = int(
            np.argmax(
                np.histogram([mda_distance], bins=np.linspace(0.0, 6.0, 7))[0]
            )
        )
        ase_bin = int(
            np.argmax(
                np.histogram([ase_distance], bins=np.linspace(0.0, 6.0, 7))[0]
            )
        )
        assert mda_bin == 5
        assert ase_bin == 4

    assert [
        frame["diagonal_pairs_excluded"] for frame in trace["frames"]
    ] == [expected_excluded_pairs, expected_excluded_pairs]
    assert [
        frame["raw_histogram_counts_before_exclusion"]
        for frame in trace["frames"]
    ] == [
        [3, 0, 2, 2, 0, 2],
        [3, 2, 0, 2, 0, 2],
    ]
    assert [
        frame["histogram_counts_after_diagonal_exclusion"]
        for frame in trace["frames"]
    ] == [
        [0, 0, 2, 2, 0, 2],
        [0, 2, 0, 2, 0, 2],
    ]
    assert trace["aggregate_capped_histogram_counts"] == [0, 2, 2, 4, 0, 4]
    assert trace["interrdf_raw_counts"] == [0, 2, 2, 4, 0, 4]
    np.testing.assert_array_equal(
        trace["aggregate_capped_histogram_counts"], trace["interrdf_raw_counts"]
    )
    assert reference["aggregate_bin_counts"] == [0, 2, 2, 4, 2, 2]
    assert reference["normalization_pair_count_per_frame"] == 6

    edges = np.asarray(trace["edges_angstrom"], dtype=float)
    shell_volumes = (4.0 / 3.0) * np.pi * np.diff(edges**3)
    mean_volume = trace["interrdf_volume_cumulative_angstrom3"] / len(frames)
    normalization = len(frames) * shell_volumes * (6 / mean_volume)
    np.testing.assert_allclose(
        np.asarray(result["result"]["rdf"], dtype=float),
        trace["interrdf_rdf"],
        rtol=1e-12,
        atol=1e-12,
    )
    np.testing.assert_allclose(
        np.asarray(result["result"]["rdf"], dtype=float) * normalization,
        trace["interrdf_raw_counts"],
        rtol=1e-6,
        atol=1e-10,
    )
    assert result["result"]["self_pair_policy"] == "exclude_identical_index_pairs"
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

