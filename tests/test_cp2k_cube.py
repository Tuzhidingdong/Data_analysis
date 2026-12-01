from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

ase = pytest.importorskip("ase")

from ase.units import Bohr

from data_analysis.cp2k_cube import (
    CubeReadError,
    parse_cube_file,
    persist_cube_volume,
    read_cube_artifact,
)
from data_analysis.dft_cube_slice import extract_cube_slice, plot_cube_slice
from data_analysis.register import register_inputs


def _cube_text(
    *,
    counts=(2, 3, 4),
    vectors=((1.0, 0.0, 0.0), (0.2, 1.0, 0.0), (0.0, 0.3, 1.0)),
    origin=(0.1, 0.2, 0.3),
    values=None,
    atom_count=1,
    comment="synthetic redistributable Cube fixture",
    second_comment="",
    atom_coordinates=(0.1, 0.2, 0.3),
    coordinate_unit="bohr",
):
    if values is None:
        values = np.arange(np.prod(counts), dtype=float).reshape(counts)
    signs = 1 if coordinate_unit == "bohr" else -1
    lines = [
        comment,
        second_comment,
        f"{atom_count} {origin[0]} {origin[1]} {origin[2]}",
    ]
    for count, vector in zip(counts, vectors):
        lines.append(
            f"{signs * count} {vector[0]} {vector[1]} {vector[2]}"
        )
    lines.append(
        f"1 0.0 {atom_coordinates[0]} {atom_coordinates[1]} {atom_coordinates[2]}"
    )
    flat_values = np.asarray(values).ravel(order="C")
    lines.extend(
        " ".join(f"{value:.12g}" for value in flat_values[offset:offset + 6])
        for offset in range(0, flat_values.size, 6)
    )
    return "\n".join(lines) + "\n"


def _write(path: Path, content: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="ascii")
    return path


def test_ase_cube_reader_retains_actual_non_cubic_field_and_skew_geometry(tmp_path: Path):
    counts = (2, 3, 4)
    vectors = ((1.0, 0.0, 0.0), (-0.2, 1.0, 0.0), (0.0, 0.3, -1.0))
    values = np.arange(24, dtype=float).reshape(counts)
    source = _write(
        tmp_path / "non-cubic-skew.cube",
        _cube_text(counts=counts, vectors=vectors, values=values),
    )
    before = hashlib.sha256(source.read_bytes()).hexdigest()

    parsed = parse_cube_file(source)

    assert parsed.values.shape == counts
    assert parsed.values.dtype == values.dtype
    np.testing.assert_array_equal(parsed.values, values)
    assert parsed.metadata["parser"]["id"] == "ase.io.cube.read_cube"
    assert parsed.metadata["parser"]["software_version"] != "unknown"
    assert parsed.metadata["parser"]["bohr_angstrom"] == float(Bohr)
    assert parsed.metadata["voxel_count"] == 24
    assert parsed.metadata["finite_value_count"] == 24
    assert parsed.metadata["source_sha256"] == before
    assert parsed.metadata["origin_angstrom"] == pytest.approx(np.array([0.1, 0.2, 0.3]) * float(Bohr))
    np.testing.assert_allclose(
        parsed.metadata["voxel_vectors_angstrom"],
        np.asarray(vectors) * float(Bohr),
        rtol=1e-8,
    )
    assert parsed.metadata["parsed_composition"] == {"H": 1}
    assert parsed.metadata["field"] == {
        "role": "unknown", "name": "unknown", "unit": "unknown",
        "identity_basis": "unknown",
    }
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before



def test_negative_grid_vector_components_are_preserved(tmp_path: Path):
    vectors = ((1.0, 0.0, 0.0), (-0.25, 1.0, 0.0), (0.1, -0.2, 1.0))
    source = _write(
        tmp_path / "negative-vector-components.cube",
        _cube_text(counts=(2, 2, 2), vectors=vectors, values=np.arange(8, dtype=float)),
    )
    parsed = parse_cube_file(source)
    assert parsed.metadata["voxel_vectors_angstrom"][1] == pytest.approx(np.asarray(vectors[1]) * float(Bohr))
    assert parsed.metadata["voxel_vectors_angstrom"][2] == pytest.approx(np.asarray(vectors[2]) * float(Bohr))

def test_negative_grid_counts_preserve_angstrom_coordinate_convention(tmp_path: Path):
    counts = (2, 3, 4)
    vectors = ((0.5, 0.0, 0.0), (0.1, 0.6, 0.0), (0.0, 0.2, 0.7))
    values = np.arange(24, dtype=float).reshape(counts)
    source = _write(
        tmp_path / "negative-counts-angstrom.cube",
        _cube_text(
            counts=counts, vectors=vectors, values=values,
            origin=(1.2, -0.5, 2.0), coordinate_unit="angstrom",
            atom_coordinates=(0.4, 0.5, 0.6),
        ),
    )

    parsed = parse_cube_file(source, coordinate_unit_override="angstrom")

    np.testing.assert_array_equal(parsed.values, values)
    assert parsed.metadata["source_coordinate_unit"] == "angstrom"
    assert parsed.metadata["coordinate_unit_basis"] == "explicit_caller_override"
    assert parsed.metadata["origin_angstrom"] == pytest.approx([1.2, -0.5, 2.0])
    np.testing.assert_allclose(parsed.metadata["voxel_vectors_angstrom"], vectors)
    np.testing.assert_allclose(
        parsed.metadata["atom_positions_angstrom"],
        [[0.4, 0.5, 0.6]],
        rtol=0,
        atol=1e-12,
    )



def test_missing_cube_source_is_classified_as_source_unavailable(tmp_path: Path):
    missing = tmp_path / "missing.cube"
    with pytest.raises(CubeReadError) as caught:
        parse_cube_file(missing)
    assert caught.value.status == "source_unavailable"
    assert caught.value.stage == "source_resolution"
    assert caught.value.diagnostics["source_path"] == str(missing.resolve())


def test_negative_count_unit_is_not_guessed_without_explicit_override(tmp_path: Path):
    source = _write(
        tmp_path / "negative-counts-ambiguous.cube",
        _cube_text(counts=(2, 2, 2), coordinate_unit="angstrom"),
    )
    with pytest.raises(CubeReadError) as caught:
        parse_cube_file(source)
    assert caught.value.stage == "coordinate_unit_resolution"
    assert caught.value.status == "unsupported_format"


def test_positive_nval_greater_than_one_is_rejected(tmp_path: Path):
    text = _cube_text(counts=(2, 2, 2))
    lines = text.splitlines()
    lines[2] = lines[2] + ' 2'
    source = _write(tmp_path / "nval-two.cube", "\n".join(lines) + "\n")
    with pytest.raises(CubeReadError) as caught:
        parse_cube_file(source)
    assert caught.value.status == "unsupported_format"
    assert "multiple scalar values" in caught.value.message

def test_equivalent_cube_loop_annotations_normalize_array_and_geometry_to_xyz(tmp_path: Path):
    xyz_counts = (2, 3, 4)
    xyz_vectors = (
        (1.0, 0.0, 0.0),
        (0.2, 1.0, 0.0),
        (0.0, 0.3, 1.0),
    )
    xyz_values = np.arange(24, dtype=float).reshape(xyz_counts)
    zyx_values = xyz_values.transpose((2, 1, 0))
    zyx_vectors = tuple(reversed(xyz_vectors))

    xyz_source = _write(
        tmp_path / "loop-xyz.cube",
        _cube_text(
            counts=xyz_counts,
            vectors=xyz_vectors,
            values=xyz_values,
            second_comment="OUTER LOOP: X, MIDDLE LOOP: Y, INNER LOOP: Z",
        ),
    )
    zyx_source = _write(
        tmp_path / "loop-zyx.cube",
        _cube_text(
            counts=tuple(reversed(xyz_counts)),
            vectors=zyx_vectors,
            values=zyx_values,
            second_comment="OUTER LOOP: Z, MIDDLE LOOP: Y, INNER LOOP: X",
        ),
    )

    xyz = parse_cube_file(xyz_source)
    zyx = parse_cube_file(zyx_source)

    assert xyz.values.shape == zyx.values.shape == xyz_counts
    np.testing.assert_array_equal(xyz.values, xyz_values)
    np.testing.assert_array_equal(zyx.values, xyz_values)
    assert xyz.metadata["data_axis_order"] == ["X", "Y", "Z"]
    assert zyx.metadata["data_axis_order"] == ["X", "Y", "Z"]
    assert xyz.metadata["source_loop_order"] == ["X", "Y", "Z"]
    assert zyx.metadata["source_loop_order"] == ["Z", "Y", "X"]
    np.testing.assert_allclose(
        xyz.metadata["voxel_vectors_angstrom"],
        zyx.metadata["voxel_vectors_angstrom"],
        rtol=0,
        atol=1e-12,
    )
    np.testing.assert_allclose(
        xyz.metadata["voxel_vectors_angstrom"],
        np.asarray(xyz_vectors) * float(Bohr),
        rtol=0,
        atol=1e-12,
    )


def test_multi_dataset_cube_is_rejected_instead_of_selecting_one(tmp_path: Path):
    text = _cube_text(
        counts=(2, 2, 2), values=np.arange(8, dtype=float),
        atom_count=-1,
    )
    lines = text.splitlines()
    lines.insert(7, "2 10 20")
    lines[-1] += " 99"
    source = _write(tmp_path / "multi.cube", "\n".join(lines) + "\n")

    with pytest.raises(CubeReadError, match="multiple scalar values/datasets") as caught:
        parse_cube_file(source)
    assert caught.value.status == "unsupported_format"
    assert caught.value.stage == "header_validation"


def test_truncated_voxel_payload_reports_ase_stage(tmp_path: Path):
    source = _write(
        tmp_path / "truncated.cube",
        _cube_text(counts=(2, 2, 2), values=np.arange(7, dtype=float)),
    )

    with pytest.raises(CubeReadError) as caught:
        parse_cube_file(source)
    assert caught.value.status == "corrupt_input"
    assert caught.value.stage == "ase_read_cube"
    assert caught.value.diagnostics["expected_data_shape"] == [2, 2, 2]


def test_non_numeric_and_non_finite_payloads_fail_closed(tmp_path: Path):
    valid = _cube_text(counts=(2, 2, 2), values=np.arange(8, dtype=float))
    malformed = _write(
        tmp_path / "malformed.cube",
        valid.replace("\n0 1 2 3 4 5\n", "\n0 1 BAD 3 4 5\n", 1),
    )
    with pytest.raises(CubeReadError):
        parse_cube_file(malformed)

    nonfinite_text = _cube_text(counts=(2, 2, 2), values=np.arange(8, dtype=float))
    nonfinite_text = nonfinite_text.replace("\n0 1 2 3 4 5\n", "\n0 1 nan 3 4 5\n", 1)
    nonfinite = _write(tmp_path / "nonfinite.cube", nonfinite_text)
    with pytest.raises(CubeReadError) as caught:
        parse_cube_file(nonfinite)
    assert caught.value.stage == "field_validation"
    assert caught.value.diagnostics["nonfinite_value_count"] == 1


def test_nul_bytes_are_reported_before_ase_and_source_is_unchanged(tmp_path: Path):
    original = _cube_text(counts=(2, 2, 2), values=np.arange(8, dtype=float)).encode("ascii")
    source = _write(tmp_path / "nul-byte-input.cube", original.replace(b"0 1 2", b"0\x001 2", 1))
    before = hashlib.sha256(source.read_bytes()).hexdigest()

    with pytest.raises(CubeReadError) as caught:
        parse_cube_file(source)

    assert caught.value.status == "corrupt_input"
    assert caught.value.stage == "nul_byte_preflight"
    assert caught.value.diagnostics["nul_byte_count"] == 1
    assert caught.value.diagnostics["first_nul_byte_offsets"]
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before


def test_file_backed_npy_round_trip_and_separate_external_composition(tmp_path: Path):
    source = _write(
        tmp_path / "composition.cube",
        _cube_text(counts=(2, 2, 2), values=np.arange(8, dtype=float)),
    )
    source_before = hashlib.sha256(source.read_bytes()).hexdigest()
    volume = parse_cube_file(
        source,
        external_sample_metadata={"sample_id": "external-sample", "composition": {"Cu": 1}},
    )
    assert volume.metadata["parsed_composition"] == {"H": 1}
    assert volume.metadata["external_sample_metadata"]["composition"] == {"Cu": 1}
    assert volume.metadata["external_composition_mismatch"] is True
    assert any("differs from external sample metadata" in item for item in volume.metadata["warnings"])

    persisted = persist_cube_volume(volume, tmp_path / "derived")
    round_trip = np.load(persisted["values_path"], allow_pickle=False)
    np.testing.assert_array_equal(round_trip, volume.values)
    saved_metadata = json.loads(Path(persisted["metadata_path"]).read_text(encoding="utf-8"))
    assert saved_metadata["storage"]["shape"] == [2, 2, 2]
    assert "values" not in saved_metadata
    values_path = Path(persisted["values_path"])
    assert saved_metadata["storage"]["size_bytes"] == values_path.stat().st_size
    assert saved_metadata["storage"]["sha256"] == hashlib.sha256(values_path.read_bytes()).hexdigest()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == source_before


def test_cube_artifact_read_then_slice_plot_creates_traceable_artifacts(tmp_path: Path):
    pytest.importorskip("matplotlib")
    pytest.importorskip("PIL")
    project = tmp_path / "project"
    project.mkdir()
    source = _write(
        tmp_path / "source.cube",
        _cube_text(counts=(3, 3, 3), values=np.arange(27, dtype=float)),
    )
    source_before = hashlib.sha256(source.read_bytes()).hexdigest()
    registered = register_inputs(project, source, source_class="computational_output")
    source_id = registered["artifact_ids"][0]

    read_result = read_cube_artifact(project, source_id)
    assert read_result["status"] == "parsed"
    assert "values" not in read_result["data"]
    storage = read_result["data"]["storage"]
    stored_values_path = project / storage["path"]
    assert storage["size_bytes"] == stored_values_path.stat().st_size
    assert storage["sha256"] == hashlib.sha256(stored_values_path.read_bytes()).hexdigest()
    volume_id = read_result["data"]["volume_artifact_id"]
    metadata_id = read_result["data"]["metadata_artifact_id"]
    assert storage["volume_artifact_id"] == volume_id
    volume_record = json.loads(
        (project / "registry" / "artifacts" / f"{volume_id}.json").read_text(encoding="utf-8")
    )
    assert storage["volume_artifact_sha256"] == volume_record["sha256"]

    plotted = plot_cube_slice(
        project, volume_id, metadata_id,
        axis="z", index=1, export_mode="draft",
    )

    assert plotted["operation_id"] == "dft.cube.slice.plot"
    assert plotted["scientific_qc_status"] == "not_assessed"
    assert plotted["slice"]["index"] == 1
    assert plotted["output_artifacts"]["png"]["artifact"]["parent_artifact_ids"]
    assert Path(plotted["output_artifacts"]["png"]["relative_path"]).is_file() is False
    assert (project / plotted["output_artifacts"]["png"]["relative_path"]).is_file()
    assert (project / plotted["output_artifacts"]["svg"]["relative_path"]).is_file()
    assert Path(plotted["analysis_run_path"]).is_file()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == source_before


def test_slice_selection_uses_physical_plane_normal_for_skewed_grid():
    values = np.arange(24, dtype=float).reshape((2, 3, 4))
    metadata = {
        "shape": [2, 3, 4],
        "origin_angstrom": [1.0, 2.0, 3.0],
        "voxel_vectors_angstrom": [
            [1.0, 0.0, 0.0],
            [0.5, 1.0, 0.0],
            [0.2, 0.3, 1.0],
        ],
    }

    selected = extract_cube_slice(
        values, metadata, axis="z", coordinate_angstrom=4.0,
    )

    assert selected["index"] == 1
    assert selected["selected_coordinate_angstrom"] == pytest.approx(4.0)
    assert selected["shape"] == [3, 2]
    np.testing.assert_array_equal(selected["values"], values[:, :, 1].T)
    assert selected["plane_origin_angstrom"] == pytest.approx([1.2, 2.3, 4.0])
    assert selected["x_coordinates_angstrom"].shape == (3, 2)
    assert selected["y_coordinates_angstrom"].shape == (3, 2)


def test_invalid_utf8_header_reports_header_encoding_stage_and_source_sha(tmp_path: Path):
    source = tmp_path / "invalid-header.cube"
    source.write_bytes(b"first comment\ninvalid-\xff\n")
    expected_sha = hashlib.sha256(source.read_bytes()).hexdigest()

    with pytest.raises(CubeReadError) as caught:
        parse_cube_file(source)

    assert caught.value.status == "corrupt_input"
    assert caught.value.stage == "header_encoding"
    assert caught.value.diagnostics["source_sha256"] == expected_sha


def test_file_size_limit_fails_before_header_or_ase_parse(tmp_path: Path):
    source = _write(
        tmp_path / "oversized.cube",
        _cube_text(counts=(2, 2, 2), values=np.arange(8, dtype=float)),
    )
    actual_size = source.stat().st_size

    with pytest.raises(CubeReadError) as caught:
        parse_cube_file(source, max_file_bytes=actual_size - 1)

    assert caught.value.status == "corrupt_input"
    assert caught.value.stage == "resource_limit"
    assert caught.value.diagnostics["size_bytes"] == actual_size