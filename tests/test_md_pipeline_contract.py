from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from data_analysis import md_operations, md_readers
from data_analysis.artifact_store import resolve_artifact_path
from data_analysis.inventory import sha256_file
from data_analysis.register import register_inputs


XYZ = """2
i = 0, time = 0.0
H 0.0 0.0 0.0
O 1.0 0.0 0.0
2
i = 1, time = 1.0
H 0.1 0.0 0.0
O 1.1 0.0 0.0
2
i = 2, time = 2.0
H 0.2 0.0 0.0
O 1.2 0.0 0.0
2
i = 3, time = 3.0
H 0.3 0.0 0.0
O 1.3 0.0 0.0
2
i = 4, time = 4.0
H 0.4 0.0 0.0
O 1.4 0.0 0.0
"""


class _Indices(list):
    def tobytes(self) -> bytes:
        return ",".join(str(value) for value in self).encode("ascii")


class _Group:
    def __init__(self, indices=(0, 1)):
        self.indices = _Indices(indices)

    def __len__(self):
        return len(self.indices)


class _Trajectory:
    def __init__(self, n_frames=5):
        self.n_frames = n_frames
        self.transformations = []

    def __len__(self):
        return self.n_frames

    def add_transformations(self, *items):
        self.transformations.extend(items)


class _Universe:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.atoms = _Group((0, 1))
        self.trajectory = _Trajectory()

    def select_atoms(self, selection):
        if selection == "index 0":
            return _Group((0,))
        if selection == "index 1":
            return _Group((1,))
        if selection == "overlap-a":
            return _Group((0, 1))
        if selection == "overlap-b":
            return _Group((1, 2))
        return _Group((0, 1))


class _FakeMDA:
    Universe = _Universe


class _FakeRDF:
    def __init__(self, group_a, group_b, **kwargs):
        self.group_a = group_a
        self.group_b = group_b
        self.kwargs = kwargs
        self.results = type("Results", (), {
            "bins": [0.5, 1.5, 2.5],
            "rdf": [0.1, 0.8, 1.2],
        })()

    def run(self, **kwargs):
        self.run_kwargs = kwargs
        return self


class _UnusedMSD:
    def __init__(self, *args, **kwargs):
        raise AssertionError("RDF contract test must not invoke EinsteinMSD")


class _NoJump:
    pass


def _fake_mdanalysis():
    return _FakeMDA, _FakeRDF, _UnusedMSD, _NoJump


def _project(tmp_path: Path) -> tuple[Path, str]:
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = incoming / "positions.xyz"
    source.write_text(XYZ, encoding="utf-8")
    manifest = register_inputs(project, source, source_class="computational_output")
    return project, manifest["artifact_ids"][0]


def _metadata() -> dict:
    return {
        "pbc": [True, True, True],
        "cell": [10.0, 10.0, 10.0, 90.0, 90.0, 90.0],
        "units": {"length": "angstrom", "time": "ps"},
        "topology": {"atom_count": 2, "atom_order": "source trajectory order"},
    }


def _parameters(artifact_id: str) -> dict:
    return {
        "trajectory_artifact_id": artifact_id,
        "trajectory_role": "positions",
        "selection_a": "index 0",
        "selection_b": "index 1",
        "range_angstrom": [0.1, 4.0],
        "nbins": 3,
        "generate_plot": False,
    }


def _pipeline_descriptor(project: Path, artifact_id: str, role: str = "trajectory") -> dict:
    path = resolve_artifact_path(project, artifact_id)
    record = json.loads(
        (project / "registry" / "artifacts" / f"{artifact_id}.json").read_text(encoding="utf-8")
    )
    return {
        "artifact_id": artifact_id,
        "sha256": sha256_file(path),
        "format_id": record["format_id"],
        "role": role,
        "path": str(path),
    }


def _install_fake_rdf(monkeypatch):
    monkeypatch.setattr(md_operations, "_validate_xyz_atom_mapping", lambda path, cell, pbc: 5)
    monkeypatch.setattr(md_operations, "_load_mdanalysis", _fake_mdanalysis)


def _artifact_records(project: Path) -> set[str]:
    directory = project / "registry" / "artifacts"
    return {path.stem for path in directory.glob("*.json")}


def _run_pipeline(project: Path, artifact_id: str, *, parameters=None, metadata=None, key="idem-001"):
    return md_operations.run_md_operation(
        "md.rdf",
        project_root=project,
        input_artifacts=[_pipeline_descriptor(project, artifact_id)],
        parameters=_parameters(artifact_id) if parameters is None else parameters,
        metadata=_metadata() if metadata is None else metadata,
        pipeline_task_id="pipeline-task-001",
        idempotency_key=key,
        upstream_job_reference="UCAS-C1:172158",
    )


def test_pipeline_contract_returns_persisted_run_and_compact_evidence(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    _install_fake_rdf(monkeypatch)
    parameters = _parameters(artifact_id)
    metadata = _metadata()

    result = _run_pipeline(project, artifact_id, parameters=parameters, metadata=metadata)

    assert result["status"] == "completed"
    assert result["operation_id"] == "md.rdf"
    assert result["operation_version"] == "1.0.0"
    assert result["analysis_run_id"] == result["analysis_run_record"]["analysis_run_id"]
    assert result["analysis_run"] == result["analysis_run_record"]
    run = result["analysis_run_record"]
    assert run["input_artifact_ids"] == [artifact_id]
    assert run["input_hashes"] == {artifact_id: _pipeline_descriptor(project, artifact_id)["sha256"]}
    assert run["output_artifact_ids"] == [item["artifact_id"] for item in result["output_artifacts"]]
    assert run["output_hashes"] == {
        item["artifact_id"]: item["sha256"] for item in result["output_artifacts"]
    }
    assert run["parameters"]["selection_a"] == parameters["selection_a"]
    assert run["metadata"] == metadata
    assert run["md_provenance"]["source_metadata"] == metadata
    assert run["pipeline_task_id"] == "pipeline-task-001"
    assert run["idempotency_key"] == "idem-001"
    assert run["upstream_job_reference"] == "UCAS-C1:172158"
    assert run["qc_status"] == "not_assessed"
    assert run["md_provenance"]["cell_dimensions_angstrom"] == [10.0, 10.0, 10.0, 90.0, 90.0, 90.0]
    assert result["evidence_package_id"] == result["evidence_package"]["evidence_package_id"]
    assert result["evidence_package"]["md_analysis_run_count"] == 1
    evidence = result["evidence_package"]["md_analysis_runs"][0]
    assert evidence["analysis_run_id"] == run["analysis_run_id"]
    assert evidence["input_hashes"] == run["input_hashes"]
    assert evidence["output_hashes"] == run["output_hashes"]
    assert evidence["source_metadata"] == metadata
    assert evidence["qc_status"] == "not_assessed"
    assert "msd_angstrom2" not in json.dumps(result["evidence_package"])
    for output in result["output_artifacts"]:
        resolved = resolve_artifact_path(project, output["artifact_id"])
        assert sha256_file(resolved) == output["sha256"]
    record_path = Path(result["analysis_run_record_path"])
    assert record_path.is_file()
    assert json.loads(record_path.read_text(encoding="utf-8"))["analysis_run_id"] == run["analysis_run_id"]


def test_legacy_dispatcher_signature_remains_compatible(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    _install_fake_rdf(monkeypatch)

    legacy_parameters = _parameters(artifact_id)
    legacy_parameters.update({
        "pbc": [True, True, True],
        "cell_dimensions_angstrom": [10.0, 10.0, 10.0, 90.0, 90.0, 90.0],
        "position_unit": "angstrom",
        "topology_mode": "xyz_atom_labels",
    })
    result = md_operations.run_md_operation(
        project_root=project,
        operation_id="md.rdf",
        input_artifact_ids=[artifact_id],
        parameters=legacy_parameters,
    )

    assert result["status"] == "completed"
    assert result["analysis_run_id"]
    assert result["analysis_run"]["input_artifact_ids"] == [artifact_id]
    assert result["evidence_package_id"] == result["evidence_package"]["evidence_package_id"]
    assert result["analysis_run"]["qc_status"] == "not_assessed"


def _reader_capabilities(
    *, verified=True, source_sha="9fdc9d8010b854fd0a79daf912738150d4044f05",
    reason="", ase_available=True, mdanalysis_available=True,
):
    return {
        "cp2k_energy_available": bool(verified),
        "xyz_streaming_available": ase_available,
        "mdanalysis_available": mdanalysis_available,
        "chem_scitoolkit_expected_source_sha": "9fdc9d8010b854fd0a79daf912738150d4044f05",
        "chem_scitoolkit_source_sha": source_sha if verified else None,
        "chem_scitoolkit_source_verified": verified,
        "readers": [{
            "reader_id": "chem-scitoolkit-cp2k-energy",
            "available": bool(verified),
            "source_verified": verified,
            "installed_source_sha": source_sha if verified else None,
            "availability_reason": reason or ("verified exact Git source" if verified else "source is not verified"),
        }],
    }


def test_md_capabilities_reads_b1_capabilities_once(monkeypatch):
    calls = 0

    def capabilities():
        nonlocal calls
        calls += 1
        return _reader_capabilities()

    monkeypatch.setattr(md_operations, "_module_available", lambda name: True)
    monkeypatch.setattr(md_operations, "md_reader_capabilities", capabilities)

    md_operations.md_capabilities(format_id="xyz_trajectory")

    assert calls == 1


def test_capabilities_distinguish_trajectory_energy_and_unknown_formats(monkeypatch):
    available_modules = {"ase.io", "MDAnalysis", "my_sci_toolkit.md.analysis"}
    monkeypatch.setattr(md_operations, "_module_available", lambda name: name in available_modules)
    monkeypatch.setattr(md_operations, "md_reader_capabilities", lambda: _reader_capabilities())

    trajectory = md_operations.md_capabilities(format_id="xyz_trajectory")
    assert trajectory["supported"] is True
    assert trajectory["available"] is True
    assert trajectory["reader_available"] is True
    assert trajectory["required_metadata"] == []
    assert trajectory["legacy_required_metadata"] == ["pbc", "cell", "units", "topology"]

    energy = md_operations.md_capabilities(format_id="cp2k_energy_trajectory")
    assert energy["supported"] is False
    assert energy["available"] is True
    assert energy["reader_available"] is True
    assert energy["parsing_supported"] is True
    assert energy["status"] == "unsupported_for_rdf_msd"
    assert energy["usable_for_operations"] == []

    monkeypatch.setattr(
        md_operations, "md_reader_capabilities",
        lambda: _reader_capabilities(verified=False, reason="direct_url.json is missing"),
    )
    energy_unavailable = md_operations.md_capabilities(format_id="cp2k_energy_trajectory")
    assert energy_unavailable["supported"] is False
    assert energy_unavailable["reader_available"] is False
    assert energy_unavailable["parsing_supported"] is False
    assert "direct_url.json is missing" in energy_unavailable["availability_reason"]

    single_frame = md_operations.md_capabilities(format_id="xyz")
    assert single_frame["supported"] is False
    assert single_frame["status"] == "unsupported_for_rdf_msd"

    unknown = md_operations.md_capabilities(format_id="unknown_format")
    assert unknown["supported"] is False
    assert unknown["available"] is False
    assert unknown["status"] == "unsupported"


def test_format_capability_reports_missing_optional_tool_separately(monkeypatch):
    monkeypatch.setattr(
        md_operations, "_module_available",
        lambda name: name == "ase.io",
    )
    monkeypatch.setattr(
        md_operations, "md_reader_capabilities",
        lambda: _reader_capabilities(verified=False, mdanalysis_available=False),
    )
    capability = md_operations.md_capabilities(format_id="xyz_trajectory")
    assert capability["supported"] is True
    assert capability["available"] is False
    assert capability["status"] == "unavailable"
    assert capability["reader_available"] is True
    assert capability["analysis_tool_available"] is False


@pytest.mark.parametrize(
    ("mutate", "expected_code"),
    [
        ("sha", "ARTIFACT_HASH_MISMATCH"),
        ("format", "ARTIFACT_FORMAT_MISMATCH"),
        ("path", "ARTIFACT_PATH_MISMATCH"),
    ],
)
def test_pipeline_artifact_descriptor_is_verified_before_analysis(
    tmp_path: Path, monkeypatch, mutate: str, expected_code: str
):
    project, artifact_id = _project(tmp_path)
    _install_fake_rdf(monkeypatch)
    descriptor = _pipeline_descriptor(project, artifact_id)
    if mutate == "sha":
        descriptor["sha256"] = "0" * 64
    elif mutate == "format":
        descriptor["format_id"] = "cp2k_energy_trajectory"
    else:
        descriptor["path"] = str(tmp_path / "forged.xyz")

    before = _artifact_records(project)
    result = md_operations.run_md_operation(
        "md.rdf",
        project_root=project,
        input_artifacts=[descriptor],
        parameters=_parameters(artifact_id),
        metadata=_metadata(),
        pipeline_task_id="bad-descriptor-task",
        idempotency_key="bad-descriptor-key",
    )
    assert result["status"] == "blocked"
    assert result["blocker"]["code"] == expected_code
    assert _artifact_records(project) == before
    assert not list((project / "registry" / "analysis_runs").glob("*.json"))


def test_parameter_metadata_conflict_blocks_without_side_effects(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    _install_fake_rdf(monkeypatch)
    parameters = _parameters(artifact_id)
    parameters["position_unit"] = "nm"
    metadata = _metadata()
    before = _artifact_records(project)

    result = _run_pipeline(project, artifact_id, parameters=parameters, metadata=metadata)

    assert result["status"] == "blocked"
    assert result["blocker"]["code"] == "METADATA_PARAMETER_CONFLICT"
    assert _artifact_records(project) == before
    assert not list((project / "registry" / "analysis_runs").glob("*.json"))


def test_same_idempotency_request_reuses_artifacts_run_and_evidence(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    _install_fake_rdf(monkeypatch)
    first = _run_pipeline(project, artifact_id, key="stable-key")
    first_artifacts = _artifact_records(project)
    first_run_files = sorted(path.name for path in (project / "registry" / "analysis_runs").glob("*.json"))

    second = _run_pipeline(project, artifact_id, key="stable-key")

    assert first["status"] == second["status"] == "completed"
    assert second["idempotent_reuse"] is True
    assert second["analysis_run_id"] == first["analysis_run_id"]
    assert [item["artifact_id"] for item in second["output_artifacts"]] == [
        item["artifact_id"] for item in first["output_artifacts"]
    ]
    assert second["evidence_package_id"] == first["evidence_package_id"]
    assert _artifact_records(project) == first_artifacts
    assert sorted(path.name for path in (project / "registry" / "analysis_runs").glob("*.json")) == first_run_files


def test_same_idempotency_key_with_changed_parameters_fails_closed(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    _install_fake_rdf(monkeypatch)
    first = _run_pipeline(project, artifact_id, key="conflict-key")
    before = _artifact_records(project)
    changed = _parameters(artifact_id)
    changed["selection_b"] = "index 0"

    second = _run_pipeline(project, artifact_id, parameters=changed, key="conflict-key")

    assert first["status"] == "completed"
    assert second["status"] == "blocked"
    assert second["blocker"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert _artifact_records(project) == before


def test_same_idempotency_key_with_changed_source_metadata_fails_closed(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    _install_fake_rdf(monkeypatch)
    first = _run_pipeline(project, artifact_id, key="metadata-conflict-key")
    before = _artifact_records(project)
    changed = _metadata()
    changed["units"] = {"length": "nanometer", "time": "ps"}

    second = _run_pipeline(project, artifact_id, metadata=changed, key="metadata-conflict-key")

    assert first["status"] == "completed"
    assert second["status"] == "blocked"
    assert second["blocker"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert _artifact_records(project) == before


def test_missing_optional_analysis_tool_blocks_before_output_creation(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    monkeypatch.setattr(md_operations, "_validate_xyz_atom_mapping", lambda path, cell, pbc: 5)
    monkeypatch.setattr(
        md_operations, "_load_mdanalysis",
        lambda: (_ for _ in ()).throw(md_operations.MDBlocker(
            "OPTIONAL_TOOL_UNAVAILABLE", "MDAnalysis is not installed"
        )),
    )
    before = _artifact_records(project)

    result = _run_pipeline(project, artifact_id)

    assert result["status"] == "tool_unavailable"
    assert result["blocker"]["code"] == "OPTIONAL_TOOL_UNAVAILABLE"
    assert _artifact_records(project) == before
    assert not list((project / "registry" / "analysis_runs").glob("*.json"))


def test_missing_required_metadata_blocks_before_output_creation(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    _install_fake_rdf(monkeypatch)
    metadata = _metadata()
    metadata.pop("pbc")
    before = _artifact_records(project)

    result = _run_pipeline(project, artifact_id, metadata=metadata)

    assert result["status"] == "blocked"
    assert result["blocker"]["code"] == "UNSUPPORTED_PBC"
    assert _artifact_records(project) == before
    assert not list((project / "registry" / "analysis_runs").glob("*.json"))


def test_operation_descriptors_keep_implemented_separate_from_availability(monkeypatch):
    monkeypatch.setattr(md_operations, "_module_available", lambda name: False)
    operations = {item["operation_id"]: item for item in md_operations.list_md_operations()}
    assert operations["md.rdf"]["status"] == "implemented"
    assert operations["md.msd"]["status"] == "implemented"
    assert operations["md.rdf"]["operation_version"] == "1.0.0"
    assert operations["md.rdf"]["required_metadata"] == []
    assert operations["md.rdf"]["legacy_required_metadata"] == ["pbc", "cell", "units", "topology"]
    assert operations["md.msd"]["availability_status"] == "unavailable"

@pytest.mark.parametrize(
    ("source_case", "expected_reason"),
    [
        ("missing_direct_url", "direct_url.json is missing"),
        ("wrong_repository", "installed source is not"),
        ("missing_vcs_info", "no verifiable Git vcs_info.commit_id"),
        ("wrong_commit", "installed"),
    ],
)
def test_b1_source_verification_reasons_flow_into_energy_capability(
    monkeypatch, source_case: str, expected_reason: str
):
    pinned = md_readers.CHEM_SCI_TOOLKIT_SOURCE_SHA

    class Distribution:
        version = "0.1.0"

        def read_text(self, name):
            assert name == "direct_url.json"
            if source_case == "missing_direct_url":
                return None
            document = {"url": "https://github.com/Tuzhidingdong/chem-scitoolkit.git"}
            if source_case == "wrong_repository":
                document["url"] = "https://github.com/other/chem-scitoolkit.git"
            elif source_case == "missing_vcs_info":
                pass
            elif source_case == "wrong_commit":
                document["vcs_info"] = {
                    "vcs": "git",
                    "commit_id": "0" * 40,
                }
            return json.dumps(document)

    monkeypatch.setattr(md_readers.importlib.util, "find_spec", lambda module: object())
    monkeypatch.setattr(md_readers.importlib.metadata, "distribution", lambda name: Distribution())
    capability = md_operations.md_capabilities(format_id="cp2k_energy_trajectory")

    assert capability["reader_available"] is False
    assert capability["parsing_supported"] is False
    reason = capability["availability_reason"]
    assert expected_reason.lower() in str(reason).lower()
    assert pinned not in str(capability.get("chem_scitoolkit_source_sha"))


def test_msd_unverified_cst_source_blocks_before_mdanalysis_and_without_side_effects(
    tmp_path: Path, monkeypatch
):
    project, artifact_id = _project(tmp_path)
    descriptor = _pipeline_descriptor(project, artifact_id)
    monkeypatch.setattr(md_operations, "_validate_xyz_atom_mapping", lambda path, cell, pbc: 5)
    monkeypatch.setattr(
        md_operations,
        "md_reader_capabilities",
        lambda: _reader_capabilities(
            verified=False,
            reason="PEP 610 direct_url.json is missing",
        ),
    )

    def unexpected_mdanalysis_import():
        raise AssertionError("MDAnalysis must not be imported when the pinned CST source is unverified")

    monkeypatch.setattr(md_operations, "_load_mdanalysis", unexpected_mdanalysis_import)
    before_artifacts = _artifact_records(project)
    parameters = {
        "trajectory_artifact_id": artifact_id,
        "trajectory_role": "positions",
        "selection": "all",
        "msd_type": "x",
        "time_step_ps": 0.5,
        "coordinates_unwrapped": True,
        "generate_plot": False,
    }
    result = md_operations.run_md_operation(
        "md.msd",
        project_root=project,
        input_artifacts=[descriptor],
        parameters=parameters,
        metadata=_metadata(),
        pipeline_task_id="unverified-cst-task",
        idempotency_key="unverified-cst-key",
    )

    assert result["status"] == "tool_unavailable"
    assert result["blocker"]["code"] == "DIFFUSION_FITTER_UNAVAILABLE"
    assert "direct_url.json is missing" in result["blocker"]["message"]
    assert _artifact_records(project) == before_artifacts
    assert not list((project / "registry" / "analysis_runs").glob("*.json"))
    assert not (project / "data" / "derived" / "md").exists()


def test_msd_availability_requires_verified_cst_but_rdf_does_not(monkeypatch):
    modules = {"ase.io", "MDAnalysis", "my_sci_toolkit.md.analysis"}
    monkeypatch.setattr(md_operations, "_module_available", lambda name: name in modules)
    monkeypatch.setattr(
        md_operations, "md_reader_capabilities",
        lambda: _reader_capabilities(
            verified=False,
            reason="installed chem-scitoolkit source commit does not match the pin",
        ),
    )

    operations = {item["operation_id"]: item for item in md_operations.list_md_operations()}
    assert operations["md.rdf"]["available"] is True
    assert operations["md.msd"]["available"] is False
    assert operations["md.msd"]["availability"]["chem_scitoolkit_source_verified"] is False
    assert "does not match the pin" in operations["md.msd"]["availability_reason"]


def _write_extxyz(path: Path, frames, cells):
    ase = pytest.importorskip("ase")
    from ase import Atoms
    from ase.io import write

    atoms = [
        Atoms(
            symbols=["H", "O"],
            positions=positions,
            cell=cell,
            pbc=[True, True, True],
        )
        for positions, cell in zip(frames, cells)
    ]
    write(str(path), atoms, format="extxyz")


@pytest.mark.parametrize("cell_kind", ["orthogonal", "triclinic"])
def test_ase_embedded_canonical_cell_vectors_are_accepted(tmp_path: Path, cell_kind: str):
    pytest.importorskip("ase")
    from ase.cell import Cell

    if cell_kind == "orthogonal":
        cell = [
            [10.0, 0.0, 0.0],
            [0.0, 10.0, 0.0],
            [0.0, 0.0, 10.0],
        ]
    else:
        cell = Cell.fromcellpar([10.0, 11.0, 12.0, 80.0, 75.0, 70.0]).array.tolist()
    mode, dimensions, input_form = md_operations._cell_dimensions_from_metadata(
        {"vectors_angstrom": cell}
    )
    path = tmp_path / f"{cell_kind}.extxyz"
    _write_extxyz(
        path,
        [
            [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]],
            [[0.1, 0.0, 0.0], [1.1, 0.0, 0.0]],
        ],
        [cell, cell],
    )

    assert mode == "constant"
    assert input_form == "three_by_three_vectors_angstrom_canonical_frame"
    assert md_operations._validate_xyz_atom_mapping(path, dimensions, [True, True, True]) == 2


def test_rotated_orthogonal_metadata_cell_is_blocked(tmp_path: Path):
    pytest.importorskip("ase")
    project, artifact_id = _project(tmp_path)
    descriptor = _pipeline_descriptor(project, artifact_id)
    metadata = _metadata()
    metadata["cell"] = [
        [0.0, 10.0, 0.0],
        [-10.0, 0.0, 0.0],
        [0.0, 0.0, 10.0],
    ]
    before = _artifact_records(project)

    result = md_operations.run_md_operation(
        "md.rdf",
        project_root=project,
        input_artifacts=[descriptor],
        parameters=_parameters(artifact_id),
        metadata=metadata,
        pipeline_task_id="rotated-metadata-cell",
        idempotency_key="rotated-metadata-cell",
    )

    assert result["status"] == "blocked"
    assert result["blocker"]["code"] == "NONCANONICAL_CELL_ORIENTATION_UNSUPPORTED"
    assert _artifact_records(project) == before
    assert not list((project / "registry" / "analysis_runs").glob("*.json"))
    assert not (project / "data" / "derived" / "md").exists()


def test_rotated_embedded_extxyz_cell_with_same_lengths_and_angles_is_blocked(
    tmp_path: Path
):
    pytest.importorskip("ase")
    canonical = [
        [10.0, 0.0, 0.0],
        [0.0, 10.0, 0.0],
        [0.0, 0.0, 10.0],
    ]
    rotated = [
        [0.0, 10.0, 0.0],
        [-10.0, 0.0, 0.0],
        [0.0, 0.0, 10.0],
    ]
    path = tmp_path / "rotated-embedded.extxyz"
    _write_extxyz(
        path,
        [
            [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]],
            [[0.1, 0.0, 0.0], [1.1, 0.0, 0.0]],
        ],
        [rotated, rotated],
    )
    _, dimensions, _ = md_operations._cell_dimensions_from_metadata(
        {"vectors_angstrom": canonical}
    )

    with pytest.raises(md_operations.MDBlocker) as error:
        md_operations._validate_xyz_atom_mapping(path, dimensions, [True, True, True])
    assert error.value.code == "NONCANONICAL_CELL_ORIENTATION_UNSUPPORTED"


def test_embedded_extxyz_cell_change_between_frames_is_blocked(tmp_path: Path):
    pytest.importorskip("ase")
    first = [
        [10.0, 0.0, 0.0],
        [0.0, 10.0, 0.0],
        [0.0, 0.0, 10.0],
    ]
    second = [
        [10.0, 0.0, 0.0],
        [0.0, 10.2, 0.0],
        [0.0, 0.0, 10.0],
    ]
    path = tmp_path / "variable-cell.extxyz"
    _write_extxyz(
        path,
        [
            [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]],
            [[0.1, 0.0, 0.0], [1.1, 0.0, 0.0]],
        ],
        [first, second],
    )
    _, dimensions, _ = md_operations._cell_dimensions_from_metadata(
        {"vectors_angstrom": first}
    )

    with pytest.raises(md_operations.MDBlocker) as error:
        md_operations._validate_xyz_atom_mapping(path, dimensions, [True, True, True])
    assert error.value.code == "VARIABLE_CELL_UNSUPPORTED"


def test_six_parameter_cell_form_is_explicitly_recorded_as_canonical_frame():
    _, dimensions, input_form = md_operations._cell_dimensions_from_metadata(
        [10.0, 11.0, 12.0, 80.0, 75.0, 70.0]
    )
    assert dimensions == [10.0, 11.0, 12.0, 80.0, 75.0, 70.0]
    assert input_form == "six_dimensions_canonical_frame"

def test_ase_standard_form_rotation_preserves_cell_and_cartesian_geometry():
    pytest.importorskip("ase")
    import numpy as np
    from ase.cell import Cell

    rotated_cell = Cell([
        [0.0, 10.0, 0.0],
        [-10.0, 0.0, 0.0],
        [0.0, 0.0, 10.0],
    ])
    positions_in_original_frame = np.asarray([
        [0.5, 1.0, 1.0],
        [9.5, 1.0, 1.0],
        [3.0, 4.0, 2.0],
    ])
    canonical_cell, q = rotated_cell.standard_form(form="lower")
    positions_in_canonical_frame = positions_in_original_frame @ q.T

    # ASE supplies Q and its documented relation rcell @ Q = cell.
    # Applying the same orthogonal transform to Cartesian positions preserves
    # their physical pair distances; production currently blocks this input
    # rather than applying an unverified coordinate conversion.
    np.testing.assert_allclose(canonical_cell.array @ q, rotated_cell.array, atol=1e-10)
    original_pair_distances = np.linalg.norm(
        positions_in_original_frame[1:] - positions_in_original_frame[:1], axis=1
    )
    canonical_pair_distances = np.linalg.norm(
        positions_in_canonical_frame[1:] - positions_in_canonical_frame[:1], axis=1
    )
    np.testing.assert_allclose(canonical_pair_distances, original_pair_distances, atol=1e-10)


def test_embedded_extxyz_frame_orientation_change_is_blocked(tmp_path: Path):
    pytest.importorskip("ase")
    canonical = [
        [10.0, 0.0, 0.0],
        [0.0, 10.0, 0.0],
        [0.0, 0.0, 10.0],
    ]
    rotated = [
        [0.0, 10.0, 0.0],
        [-10.0, 0.0, 0.0],
        [0.0, 0.0, 10.0],
    ]
    path = tmp_path / "orientation-changes.extxyz"
    _write_extxyz(
        path,
        [
            [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]],
            [[0.1, 0.0, 0.0], [1.1, 0.0, 0.0]],
        ],
        [canonical, rotated],
    )
    _, dimensions, _ = md_operations._cell_dimensions_from_metadata(
        {"vectors_angstrom": canonical}
    )

    with pytest.raises(md_operations.MDBlocker) as error:
        md_operations._validate_xyz_atom_mapping(path, dimensions, [True, True, True])
    assert error.value.code == "NONCANONICAL_CELL_ORIENTATION_UNSUPPORTED"

def test_canonical_3x3_metadata_is_preserved_in_analysis_run(tmp_path: Path, monkeypatch):
    pytest.importorskip("ase")
    project, artifact_id = _project(tmp_path)
    _install_fake_rdf(monkeypatch)
    metadata = _metadata()
    metadata["cell"] = [
        [10.0, 0.0, 0.0],
        [0.0, 10.0, 0.0],
        [0.0, 0.0, 10.0],
    ]

    result = _run_pipeline(project, artifact_id, metadata=metadata)

    assert result["status"] == "completed"
    run = result["analysis_run_record"]
    assert run["metadata"] == metadata
    assert run["md_provenance"]["source_metadata"]["cell"] == metadata["cell"]
    assert run["md_provenance"]["cell_input_form"] == (
        "three_by_three_vectors_angstrom_canonical_frame"
    )
    assert run["md_provenance"]["cell_validation_library"]["name"] == (
        "ASE ase.cell.Cell.standard_form(form='lower')"
    )
    assert run["md_provenance"]["cell_validation_library"]["version"] != "not-installed"
    assert run["software"]["ASE"] == run["md_provenance"]["cell_validation_library"]["version"]

def test_partially_overlapping_rdf_selections_are_typed_blocked(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    _install_fake_rdf(monkeypatch)
    parameters = _parameters(artifact_id)
    parameters["selection_a"] = "overlap-a"
    parameters["selection_b"] = "overlap-b"
    before = _artifact_records(project)

    result = _run_pipeline(project, artifact_id, parameters=parameters, key="overlap-selection")

    assert result["status"] == "blocked"
    assert result["blocker"]["code"] == "OVERLAPPING_RDF_SELECTIONS_UNSUPPORTED"
    assert _artifact_records(project) == before
    assert not list((project / "registry" / "analysis_runs").glob("*.json"))



def test_generated_md_rdf_plot_registers_exact_source_data(tmp_path: Path, monkeypatch):
    project, artifact_id = _project(tmp_path)
    _install_fake_rdf(monkeypatch)
    captured = {}

    def save_plot(x, y, *, xlabel, ylabel, title, path):
        captured["x"] = list(x)
        captured["y"] = list(y)
        captured["xlabel"] = xlabel
        captured["ylabel"] = ylabel
        Path(path).write_bytes(b"mock 600 dpi publication image")
    monkeypatch.setattr(md_operations, "_save_publication_plot", save_plot)
    monkeypatch.setattr(
        md_operations, "_chem_scitoolkit_source_state",
        lambda: (True, md_readers.CHEM_SCI_TOOLKIT_SOURCE_SHA, "", {}),
    )
    parameters = _parameters(artifact_id)
    parameters["generate_plot"] = True
    result = _run_pipeline(project, artifact_id, parameters=parameters)

    assert result["status"] == "completed"
    assert result["evidence"]["source_data_artifact_id"]
    assert result["evidence"]["source_data_sha256"]
    source = next(
        item for item in result["output_artifacts"]
        if item["artifact_id"] == result["evidence"]["source_data_artifact_id"]
    )
    source_path = resolve_artifact_path(project, source["artifact_id"])
    assert sha256_file(source_path) == result["evidence"]["source_data_sha256"]
    with source_path.open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [float(row["distance_angstrom [angstrom]"]) for row in rows] == captured["x"]
    assert [float(row["radial_distribution_function [1]"]) for row in rows] == captured["y"]
    run = json.loads(Path(result["analysis_run_record_path"]).read_text(encoding="utf-8"))
    assert source["artifact_id"] in run["output_artifact_ids"]
