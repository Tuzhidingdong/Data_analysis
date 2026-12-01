from __future__ import annotations

import hashlib
import json
import multiprocessing
import time
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("ase")

from ase.io.cube import read_cube
from ase.units import Bohr

from data_analysis import artifact_store as artifact_store_module
from data_analysis import dft_cube_3d as cube3d
from data_analysis import dft_provenance as dft_provenance_module
from data_analysis.cp2k_cube import read_cube_artifact
from data_analysis.dft_cube_3d import calculate_charge_density_difference, plot_cube_isosurface
from data_analysis.register import register_inputs



def _spawn_append_registry_event(event_path, event, identity_field, start_barrier, result_queue):
    from data_analysis.artifact_store import append_registry_event_once

    try:
        start_barrier.wait(timeout=20)
        appended = append_registry_event_once(
            event_path, event, identity_field=identity_field,
        )
        result_queue.put(("ok", appended))
    except BaseException as exc:
        result_queue.put(("error", repr(exc)))
        raise


def _spawn_hold_registry_event_lock(event_path, acquired):
    from data_analysis.artifact_store import registry_event_lock

    with registry_event_lock(event_path):
        acquired.set()
        while True:
            time.sleep(0.05)


def _spawn_append_registry_event_after_lock(event_path, event, identity_field, result_queue):
    from data_analysis.artifact_store import append_registry_event_once

    try:
        appended = append_registry_event_once(
            event_path, event, identity_field=identity_field,
        )
        result_queue.put(("ok", appended))
    except BaseException as exc:
        result_queue.put(("error", repr(exc)))
        raise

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
    expected_vectors = np.asarray(vectors) * float(Bohr)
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
    assert metadata["bohr_angstrom"] == float(Bohr)
    voxel_volume = abs(float(np.linalg.det(np.asarray(ab["result"]["data"]["voxel_vectors_angstrom"], dtype=float))))
    expected_electrons = float(np.sum(expected) * voxel_volume / (float(Bohr) ** 3))
    assert metadata["integrated_electron_count_difference"] == pytest.approx(expected_electrons, abs=1e-8)
    assert metadata["calculation_context"]["attestation_basis"] == "caller_supplied_not_independently_verified"
    assert metadata["scientific_qc_status"] == "not_assessed"
    assert outputs["cube"]["artifact"]["parent_artifact_ids"]


def test_charge_density_difference_rejects_shape_mismatch_without_resampling(tmp_path):
    project, ab, a, _b, _ = _inputs(tmp_path)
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


def test_plotly_traces_encode_exact_signed_levels_and_original_delta_hover(tmp_path, monkeypatch):
    pytest.importorskip("plotly")
    import plotly.graph_objects as go

    project, ab, a, b, _ = _inputs(tmp_path)
    difference = _calculate(project, ab, a, b)
    difference_volume = difference["output_artifacts"]["volume"]["artifact_id"]
    difference_metadata = difference["output_artifacts"]["metadata"]["artifact_id"]
    scalar = _read_density(
        project,
        tmp_path / "incoming-scalar",
        "signed-scalar",
        np.linspace(-1.0, 1.0, 27).reshape((3, 3, 3)),
        [(1, (0.5, 0.5, 0.5))],
        explicit=False,
    )

    original_write_html = go.Figure.write_html
    captured = []

    def capture_figure(self, *args, **kwargs):
        captured.append(tuple(self.data))
        return original_write_html(self, *args, **kwargs)

    monkeypatch.setattr(go.Figure, "write_html", capture_figure)

    plot_cube_isosurface(
        project, scalar["volume_id"], scalar["metadata_id"], iso_value=0.5,
    )
    plot_cube_isosurface(
        project, scalar["volume_id"], scalar["metadata_id"], iso_value=-0.5,
    )
    delta_plot = plot_cube_isosurface(
        project, difference_volume, difference_metadata, iso_value=0.5,
    )

    positive_scalar = captured[0][0]
    negative_scalar = captured[1][0]
    accumulation, depletion = captured[2]

    for trace, expected_level in (
        (positive_scalar, 0.5),
        (negative_scalar, 0.5),
        (accumulation, 0.5),
        (depletion, 0.5),
    ):
        assert trace.isomin == pytest.approx(expected_level)
        assert trace.isomax == pytest.approx(expected_level)
        assert trace.surface.count == 1

    assert "%{customdata:.6g}" in negative_scalar.hovertemplate
    assert np.min(np.asarray(negative_scalar.customdata, dtype=float)) < 0
    assert np.max(np.asarray(negative_scalar.value, dtype=float)) > 0

    assert "accumulation" in accumulation.name.lower()
    assert "depletion" in depletion.name.lower()
    assert "%{customdata:.6g}" in depletion.hovertemplate
    assert np.min(np.asarray(depletion.customdata, dtype=float)) <= -0.5
    assert np.max(np.asarray(depletion.value, dtype=float)) >= 0.5

    render_meta_path = project / delta_plot["output_artifacts"]["metadata"]["relative_path"]
    render_meta = json.loads(render_meta_path.read_text(encoding="utf-8"))
    assert render_meta["isosurface"]["actual_levels"] == [0.5, -0.5]


def test_cube_3d_rejects_multiple_surfaces_in_exact_level_api(tmp_path):
    pytest.importorskip("plotly")
    project, ab, a, b, _ = _inputs(tmp_path)
    difference = _calculate(project, ab, a, b)
    with pytest.raises(ValueError, match="supports one surface"):
        plot_cube_isosurface(
            project,
            difference["output_artifacts"]["volume"]["artifact_id"],
            difference["output_artifacts"]["metadata"]["artifact_id"],
            iso_value=0.5,
            surface_count=2,
        )


def test_recovery_record_uses_short_temp_name_near_windows_max_path(tmp_path, monkeypatch):
    directory = tmp_path
    target_name = ".owner.json"
    while True:
        candidate = directory / target_name
        current_length = len(str(candidate))
        if current_length >= 247:
            break
        component_length = min(60, 247 - current_length - 1)
        if component_length < 1:
            break
        directory = directory / ("d" * component_length)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / target_name
    assert 240 <= len(str(path)) <= 247

    cube3d._write_recovery_record(path, {"revision": 1})
    cube3d._write_recovery_record(path, {"revision": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"revision": 2}

    original_dump = cube3d.json.dump

    def fail_dump(*args, **kwargs):
        raise RuntimeError("injected recovery-record staging failure")

    monkeypatch.setattr(cube3d.json, "dump", fail_dump)
    with pytest.raises(RuntimeError, match="staging failure"):
        cube3d._write_recovery_record(path, {"revision": 3})
    monkeypatch.setattr(cube3d.json, "dump", original_dump)

    assert json.loads(path.read_text(encoding="utf-8")) == {"revision": 2}
    assert not list(directory.glob(".r*.tmp"))
    cube3d._write_recovery_record(path, {"revision": 4})
    assert json.loads(path.read_text(encoding="utf-8")) == {"revision": 4}
    assert not list(directory.glob(".r*.tmp"))


@pytest.mark.parametrize("event_kind", ["artifact", "analysis_run"])
def test_concurrent_retries_append_one_missing_registry_event(tmp_path, event_kind):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timezone

    project = tmp_path / "project"
    project.mkdir()
    event_path = project / "registry" / "events" / "events.jsonl"
    event_path.parent.mkdir(parents=True)
    unrelated = {"event_type": "unrelated_event", "event_id": "KEEP-ME"}
    event_path.write_text(json.dumps(unrelated) + "\n", encoding="utf-8")
    timestamp = datetime.now(timezone.utc).isoformat()

    if event_kind == "artifact":
        record = {
            "artifact_id": "ART-CONCURRENT-1",
            "receipt_time": timestamp,
            "sha256": "a" * 64,
            "parent_artifact_ids": ["ART-SOURCE"],
        }

        def ensure():
            cube3d._ensure_artifact_registered_event(project, record)

        identity_field, identity, target_type = "artifact_id", record["artifact_id"], "artifact_registered"
    else:
        run_template = {
            "analysis_run_id": "RUN-CONCURRENT-1",
            "operation_id": cube3d.ISOSURFACE_OPERATION,
            "operation_version": "1.0.0",
            "input_artifact_ids": ["ART-SOURCE"],
            "output_artifact_ids": ["ART-OUTPUT"],
            "input_hashes": {"ART-SOURCE": "a" * 64},
            "output_hashes": {"ART-OUTPUT": "b" * 64},
            "parameters": {"title": "same fingerprint"},
            "software": {"Data_analysis": "1.0.0"},
            "status": "completed",
        }

        def ensure():
            run = {**run_template, "completed_at": datetime.now(timezone.utc).isoformat()}
            dft_provenance_module.persist_dft_analysis_run(str(project), run)

        identity_field, identity, target_type = "analysis_run_id", run_template["analysis_run_id"], "analysis_run_recorded"

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _index: ensure(), range(24)))
    events = [json.loads(line) for line in event_path.read_text(encoding="utf-8").splitlines()]
    assert sum(
        item.get("event_type") == target_type and item.get(identity_field) == identity
        for item in events
    ) == 1
    assert unrelated in events
    if event_kind == "analysis_run":
        run_files = list((project / "registry" / "analysis_runs").glob("RUN-CONCURRENT-1.json"))
        assert len(run_files) == 1


def test_isosurface_title_change_changes_recovery_fingerprint(tmp_path):
    pytest.importorskip("plotly")
    project, kwargs, _output_directory, _sentinel = _prepare_recovery_operation(tmp_path, "isosurface")
    first = plot_cube_isosurface(**kwargs)
    second = plot_cube_isosurface(**kwargs, title="Explicit retitled surface")
    first_meta = first["output_artifacts"]["metadata"]
    second_meta = second["output_artifacts"]["metadata"]
    assert first_meta["artifact"]["provenance"]["request_fingerprint"] != second_meta["artifact"]["provenance"]["request_fingerprint"]
    metadata = json.loads((project / second_meta["relative_path"]).read_text(encoding="utf-8"))
    assert metadata["rendered_title"] == "Explicit retitled surface"
    run = json.loads(Path(second["analysis_run_path"]).read_text(encoding="utf-8"))
    assert run["parameters"]["title"] == "Explicit retitled surface"


def test_atom_tolerance_change_changes_difference_fingerprint(tmp_path):
    project, kwargs, _output_directory, _sentinel = _prepare_recovery_operation(tmp_path, "difference")
    first = calculate_charge_density_difference(**kwargs)
    second = calculate_charge_density_difference(**kwargs, atom_tolerance_angstrom=2.0e-4)
    first_meta = first["output_artifacts"]["metadata"]
    second_meta = second["output_artifacts"]["metadata"]
    assert first_meta["artifact"]["provenance"]["request_fingerprint"] != second_meta["artifact"]["provenance"]["request_fingerprint"]
    metadata = json.loads((project / second_meta["relative_path"]).read_text(encoding="utf-8"))
    assert metadata["fragment_geometry"]["atom_tolerance_angstrom"] == pytest.approx(2.0e-4)
    run = json.loads(Path(second["analysis_run_path"]).read_text(encoding="utf-8"))
    assert run["parameters"]["atom_tolerance_angstrom"] == pytest.approx(2.0e-4)


def _prepare_recovery_operation(tmp_path, operation):
    project, ab, a, b, _ = _inputs(tmp_path)
    if operation == "isosurface":
        difference = _calculate(project, ab, a, b)
        kwargs = {
            "project_root": project,
            "volume_artifact_id": difference["output_artifacts"]["volume"]["artifact_id"],
            "metadata_artifact_id": difference["output_artifacts"]["metadata"]["artifact_id"],
            "iso_value": 0.5,
        }
        output_directory = project / "data" / "derived" / "cube_isosurfaces"
    else:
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
        output_directory = project / "data" / "derived" / "cube_density_differences"
    output_directory.mkdir(parents=True, exist_ok=True)
    sentinel = output_directory / "unrelated-user-file.txt"
    sentinel.write_text("must remain byte-for-byte untouched", encoding="utf-8")
    return project, kwargs, output_directory, sentinel


@pytest.mark.parametrize(
    ("operation", "fail_at"),
    [
        ("isosurface", 1),
        ("isosurface", 2),
        ("difference", 1),
        ("difference", 2),
        ("difference", 3),
    ],
)
def test_cube_output_registration_failures_recover_same_fingerprint_without_duplicates(
    tmp_path, monkeypatch, operation, fail_at,
):
    project, kwargs, output_directory, sentinel = _prepare_recovery_operation(tmp_path, operation)
    original_register = cube3d.register_derived_artifact
    calls = {"count": 0}

    def fail_after_register(*args, **call_kwargs):
        calls["count"] += 1
        result = original_register(*args, **call_kwargs)
        if calls["count"] == fail_at:
            raise RuntimeError(f"injected registration failure {fail_at}")
        return result

    monkeypatch.setattr(cube3d, "register_derived_artifact", fail_after_register)
    function = plot_cube_isosurface if operation == "isosurface" else calculate_charge_density_difference
    with pytest.raises(RuntimeError, match="injected registration failure"):
        function(**kwargs)

    monkeypatch.setattr(cube3d, "register_derived_artifact", original_register)
    recovered = function(**kwargs)
    assert recovered["status"] == "completed"
    assert sentinel.read_text(encoding="utf-8") == "must remain byte-for-byte untouched"

    recovery_records = list(output_directory.glob("*.recovery.json"))
    assert len(recovery_records) == 1
    recovery = json.loads(recovery_records[0].read_text(encoding="utf-8"))
    event_path = project / "registry" / "events" / "events.jsonl"
    events = [json.loads(line) for line in event_path.read_text(encoding="utf-8").splitlines()]
    for spec in recovery["outputs"].values():
        artifact_id = spec["artifact_id"]
        assert (project / "registry" / "artifacts" / f"{artifact_id}.json").is_file()
        assert sum(
            event.get("event_type") == "artifact_registered"
            and event.get("artifact_id") == artifact_id
            for event in events
        ) == 1
    replay = function(**kwargs)
    assert replay["status"] == "completed"
    assert replay["analysis_run_path"] == recovered["analysis_run_path"]
    assert sentinel.read_text(encoding="utf-8") == "must remain byte-for-byte untouched"


@pytest.mark.parametrize("operation", ["isosurface", "difference"])
def test_cube_analysis_run_persistence_failure_recovers_without_duplicate_event(
    tmp_path, monkeypatch, operation,
):
    project, kwargs, _output_directory, sentinel = _prepare_recovery_operation(tmp_path, operation)
    original_append = dft_provenance_module.append_registry_event_once
    failed = {"value": False}

    def fail_before_event_append(event_path, event, *, identity_field):
        if event.get("event_type") == "analysis_run_recorded" and not failed["value"]:
            failed["value"] = True
            raise RuntimeError("injected failure after AnalysisRun publication before event append")
        return original_append(event_path, event, identity_field=identity_field)

    monkeypatch.setattr(dft_provenance_module, "append_registry_event_once", fail_before_event_append)
    function = plot_cube_isosurface if operation == "isosurface" else calculate_charge_density_difference
    with pytest.raises(RuntimeError, match="before event append"):
        function(**kwargs)
    assert failed["value"] is True

    operation_id = cube3d.ISOSURFACE_OPERATION if operation == "isosurface" else cube3d.DIFFERENCE_OPERATION
    run_dir = project / "registry" / "analysis_runs"
    run_files = list(run_dir.glob("*.json"))
    operation_runs = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in run_files
        if json.loads(path.read_text(encoding="utf-8")).get("operation_id") == operation_id
    ]
    assert len(operation_runs) == 1
    run_id = operation_runs[0]["analysis_run_id"]
    events_path = project / "registry" / "events" / "events.jsonl"
    events_before_retry = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
    assert not any(
        event.get("event_type") == "analysis_run_recorded"
        and event.get("analysis_run_id") == run_id
        for event in events_before_retry
    )

    monkeypatch.setattr(dft_provenance_module, "append_registry_event_once", original_append)
    recovered = function(**kwargs)
    assert recovered["status"] == "completed"
    run_files_after = list(run_dir.glob("*.json"))
    operation_runs_after = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in run_files_after
        if json.loads(path.read_text(encoding="utf-8")).get("operation_id") == operation_id
    ]
    assert len(operation_runs_after) == 1
    events_after = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
    assert sum(
        event.get("event_type") == "analysis_run_recorded"
        and event.get("analysis_run_id") == run_id
        for event in events_after
    ) == 1
    assert sentinel.read_text(encoding="utf-8") == "must remain byte-for-byte untouched"


@pytest.mark.parametrize(
    ("operation", "writer_stage"),
    [
        ("isosurface", "html"),
        ("isosurface", "metadata"),
        ("difference", "npy"),
        ("difference", "cube"),
        ("difference", "metadata"),
    ],
)
def test_cube_staged_file_write_failures_are_rebuilt_safely(
    tmp_path, monkeypatch, operation, writer_stage,
):
    project, kwargs, _output_directory, sentinel = _prepare_recovery_operation(tmp_path, operation)
    raised = {"value": False}

    if writer_stage == "html":
        go = pytest.importorskip("plotly.graph_objects").Figure
        original = go.write_html

        def fail_html_once(self, file, *args, **call_kwargs):
            if not raised["value"]:
                raised["value"] = True
                Path(file).write_text("partial html", encoding="utf-8")
                raise RuntimeError("injected staged HTML write failure")
            return original(self, file, *args, **call_kwargs)

        monkeypatch.setattr(go, "write_html", fail_html_once)
    elif writer_stage == "metadata":
        original = cube3d._write_json_new

        def fail_metadata_once(path, payload):
            if not raised["value"] and str(path).endswith(".metadata.json"):
                raised["value"] = True
                Path(path).write_text('{"partial":', encoding="utf-8")
                raise RuntimeError("injected staged metadata write failure")
            return original(path, payload)

        monkeypatch.setattr(cube3d, "_write_json_new", fail_metadata_once)
    elif writer_stage == "npy":
        import numpy as np_module
        original = np_module.save

        def fail_npy_once(stream, *args, **call_kwargs):
            if not raised["value"]:
                raised["value"] = True
                stream.write(b"partial npy")
                raise RuntimeError("injected staged NPY write failure")
            return original(stream, *args, **call_kwargs)

        monkeypatch.setattr(np_module, "save", fail_npy_once)
    elif writer_stage == "cube":
        ase_cube = pytest.importorskip("ase.io.cube")
        original = ase_cube.write_cube

        def fail_cube_once(stream, *args, **call_kwargs):
            if not raised["value"]:
                raised["value"] = True
                stream.write("partial cube")
                raise RuntimeError("injected staged Cube write failure")
            return original(stream, *args, **call_kwargs)

        monkeypatch.setattr(ase_cube, "write_cube", fail_cube_once)
    else:
        raise AssertionError(writer_stage)

    function = plot_cube_isosurface if operation == "isosurface" else calculate_charge_density_difference
    with pytest.raises(RuntimeError, match="injected staged"):
        function(**kwargs)
    assert raised["value"] is True

    if writer_stage == "html":
        monkeypatch.setattr(go, "write_html", original)
    elif writer_stage == "metadata":
        monkeypatch.setattr(cube3d, "_write_json_new", original)
    elif writer_stage == "npy":
        monkeypatch.setattr(np_module, "save", original)
    elif writer_stage == "cube":
        monkeypatch.setattr(ase_cube, "write_cube", original)

    recovered = function(**kwargs)
    assert recovered["status"] == "completed"
    assert sentinel.read_text(encoding="utf-8") == "must remain byte-for-byte untouched"
    assert Path(recovered["analysis_run_path"]).is_file()
    for artifact in recovered["output_artifacts"].values():
        assert (project / artifact["relative_path"]).is_file()


@pytest.mark.parametrize("operation", ["isosurface", "difference"])
def test_cube_retry_repairs_missing_append_only_artifact_event_after_record_write(
    tmp_path, monkeypatch, operation,
):
    project, kwargs, output_directory, sentinel = _prepare_recovery_operation(tmp_path, operation)
    original_write = artifact_store_module._write_json_new
    failed = {"value": False}

    def persist_record_then_interrupt(path, payload):
        original_write(path, payload)
        if (
            not failed["value"]
            and path.parent.name == "artifacts"
            and path.name.startswith("ART-D3-")
        ):
            failed["value"] = True
            raise RuntimeError("injected failure after Artifact record publication but before event append")

    monkeypatch.setattr(artifact_store_module, "_write_json_new", persist_record_then_interrupt)
    function = plot_cube_isosurface if operation == "isosurface" else calculate_charge_density_difference
    with pytest.raises(RuntimeError, match="before event append"):
        function(**kwargs)
    assert failed["value"] is True

    monkeypatch.setattr(artifact_store_module, "_write_json_new", original_write)
    recovered = function(**kwargs)
    assert recovered["status"] == "completed"
    recovery_path = next(output_directory.glob("*.recovery.json"))
    recovery = json.loads(recovery_path.read_text(encoding="utf-8"))
    events_path = project / "registry" / "events" / "events.jsonl"
    events = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
    for spec in recovery["outputs"].values():
        artifact_id = spec["artifact_id"]
        assert sum(
            event.get("event_type") == "artifact_registered"
            and event.get("artifact_id") == artifact_id
            for event in events
        ) == 1
    assert sentinel.read_text(encoding="utf-8") == "must remain byte-for-byte untouched"




@pytest.mark.parametrize(
    ("event_type", "identity_field", "identity"),
    [
        ("artifact_registered", "artifact_id", "ART-SPAWN-LOCK-1"),
        ("analysis_run_recorded", "analysis_run_id", "RUN-SPAWN-LOCK-1"),
    ],
)
def test_windows_registry_event_lock_serializes_spawned_processes(
    tmp_path, event_type, identity_field, identity,
):
    """Independent spawned processes must serialize via the OS lock, not the local RLock."""
    ctx = multiprocessing.get_context("spawn")
    event_path = tmp_path / "project" / "registry" / "events" / "events.jsonl"
    event_path.parent.mkdir(parents=True)
    unrelated_lines = [
        b'{"event_id":"KEEP-1","event_type":"unrelated_event"}\n',
        b'{"event_id":"KEEP-2","event_type":"another_unrelated_event"}\n',
    ]
    event_path.write_bytes(b"".join(unrelated_lines))
    payload = {
        "event_type": event_type,
        identity_field: identity,
        "event_id": f"{event_type}:{identity}",
        "payload": {"stable": True},
    }
    barrier = ctx.Barrier(3)
    result_queue = ctx.Queue()
    workers = [
        ctx.Process(
            target=_spawn_append_registry_event,
            args=(str(event_path), payload, identity_field, barrier, result_queue),
        )
        for _ in range(2)
    ]
    try:
        for worker in workers:
            worker.start()
        barrier.wait(timeout=20)
        results = [result_queue.get(timeout=20) for _ in workers]
        for worker in workers:
            worker.join(timeout=20)
            assert not worker.is_alive(), "spawned event writer did not terminate"
            assert worker.exitcode == 0
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join(timeout=5)
        result_queue.close()

    assert all(status == "ok" for status, _value in results), results
    assert sorted(value for _status, value in results) == [False, True]
    final_bytes = event_path.read_bytes()
    assert final_bytes.startswith(b"".join(unrelated_lines))
    lines = final_bytes.splitlines(keepends=True)
    assert lines[:2] == unrelated_lines
    assert all(line.endswith(b"\n") for line in lines)
    parsed = [json.loads(line) for line in lines]
    assert sum(
        item.get("event_type") == event_type and item.get(identity_field) == identity
        for item in parsed
    ) == 1
    assert len(parsed) == 3


def test_registry_event_lock_releases_after_process_termination_and_is_project_scoped(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    first_path = tmp_path / "project-a" / "registry" / "events" / "events.jsonl"
    second_path = tmp_path / "project-b" / "registry" / "events" / "events.jsonl"
    first_path.parent.mkdir(parents=True)
    second_path.parent.mkdir(parents=True)
    first_path.write_bytes(b'{"event_type":"keep","id":"A"}\n')
    second_path.write_bytes(b'{"event_type":"keep","id":"B"}\n')

    acquired = ctx.Event()
    holder = ctx.Process(target=_spawn_hold_registry_event_lock, args=(str(first_path), acquired))
    result_queue = ctx.Queue()
    second_event = {
        "event_type": "artifact_registered",
        "artifact_id": "ART-PROJECT-B",
        "sha256": "b" * 64,
    }
    first_event = {
        "event_type": "artifact_registered",
        "artifact_id": "ART-PROJECT-A",
        "sha256": "a" * 64,
    }
    other_project_writer = ctx.Process(
        target=_spawn_append_registry_event_after_lock,
        args=(str(second_path), second_event, "artifact_id", result_queue),
    )
    recovery_writer = None
    try:
        holder.start()
        assert acquired.wait(timeout=20), "lock holder never acquired the OS event lock"

        # An independent Project must proceed while project A's lock remains held.
        other_project_writer.start()
        status, appended = result_queue.get(timeout=10)
        other_project_writer.join(timeout=10)
        assert status == "ok" and appended is True
        assert other_project_writer.exitcode == 0

        # Abrupt process termination must release the OS-owned lock automatically.
        holder.terminate()
        holder.join(timeout=10)
        assert not holder.is_alive()
        assert holder.exitcode is not None

        recovery_writer = ctx.Process(
            target=_spawn_append_registry_event_after_lock,
            args=(str(first_path), first_event, "artifact_id", result_queue),
        )
        recovery_writer.start()
        status, appended = result_queue.get(timeout=15)
        recovery_writer.join(timeout=15)
        assert status == "ok" and appended is True
        assert recovery_writer.exitcode == 0
    finally:
        for worker in (holder, other_project_writer, recovery_writer):
            if worker is not None and worker.is_alive():
                worker.terminate()
                worker.join(timeout=5)
        result_queue.close()

    first_lines = first_path.read_bytes().splitlines()
    second_lines = second_path.read_bytes().splitlines()
    assert len(first_lines) == 2
    assert len(second_lines) == 2
    assert all(json.loads(line) for line in first_lines + second_lines)
    assert sum(json.loads(line).get("artifact_id") == "ART-PROJECT-A" for line in first_lines) == 1
    assert sum(json.loads(line).get("artifact_id") == "ART-PROJECT-B" for line in second_lines) == 1
