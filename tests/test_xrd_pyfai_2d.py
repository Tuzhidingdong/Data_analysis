from __future__ import annotations

import hashlib
import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from data_analysis.xrd_backends import pyfai_adapter as adapter
from data_analysis.xrd_backends.protocols import Diffraction2DReductionBackend
from data_analysis.xrd_models import XRDPatternData


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _inputs(tmp_path: Path, *, frames: int = 1) -> dict[str, object]:
    frame_paths = []
    for index in range(frames):
        frame = tmp_path / f"detector frame {index + 1}.edf"
        frame.write_bytes(f"frame-{index + 1}".encode())
        frame_paths.append(frame)

    poni = tmp_path / "calibration.poni"
    poni.write_text("explicit pyFAI calibration fixture\n", encoding="utf-8")
    mask = tmp_path / "mask.edf"
    mask.write_bytes(b"mask fixture")
    dark = tmp_path / "dark.edf"
    dark.write_bytes(b"dark fixture")
    flat = tmp_path / "flat.edf"
    flat.write_bytes(b"flat fixture")
    return {
        "frames": frame_paths,
        "poni": poni,
        "mask": mask,
        "dark": dark,
        "flat": flat,
    }


class FakeImage:
    def __init__(self, data: object) -> None:
        self.data = data
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeIntegrator:
    def __init__(self) -> None:
        self.dist = 0.215
        self.poni1 = 0.012
        self.poni2 = 0.013
        self.wavelength = 1.5406e-10
        self.detector = SimpleNamespace(name="Offline detector fixture")


def _fake_runtime(monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, object], list[dict]]:
    calls: dict[str, object] = {"loads": [], "opened": []}
    integration_calls: list[dict] = []
    integrator = FakeIntegrator()

    def fake_open(path: str) -> FakeImage:
        image = FakeImage([[1, 2], [3, 4]])
        calls["opened"].append((path, image))
        return image

    def fake_load(path: str) -> FakeIntegrator:
        calls["loads"].append(path)
        return integrator

    def fake_detector_factory(name: str, config: dict | None = None):
        detector = SimpleNamespace(name=name, config=config or {})
        calls.setdefault("detectors", []).append(detector)
        return detector

    def fake_azimuthal_integrator(**geometry):
        calls.setdefault("geometry", []).append(dict(geometry))
        result = FakeIntegrator()
        result.dist = geometry["dist"]
        result.poni1 = geometry["poni1"]
        result.poni2 = geometry["poni2"]
        result.wavelength = geometry["wavelength"]
        result.detector = geometry["detector"]
        return result

    fake_pyfai = SimpleNamespace(
        __version__="mock-pyFAI-2026.1",
        load=fake_load,
        detector_factory=fake_detector_factory,
        AzimuthalIntegrator=fake_azimuthal_integrator,
    )
    fake_fabio = SimpleNamespace(__version__="mock-fabio-2026.1", open=fake_open)

    real_import = importlib.import_module

    def fake_import(name: str, package: str | None = None):
        if name == "pyFAI":
            return fake_pyfai
        if name == "fabio":
            return fake_fabio
        return real_import(name, package)

    monkeypatch.setattr(adapter.importlib, "import_module", fake_import)

    def runner(image_data, received_integrator, kwargs):
        assert isinstance(received_integrator, FakeIntegrator)
        record = dict(kwargs)
        record["image_data"] = image_data
        integration_calls.append(record)
        return {
            "radial": [10.0, 11.0, 12.0],
            "intensity": [100.0, 150.0, 120.0],
            "sigma": [10.0, 12.0, 11.0],
        }

    calls["integrator"] = integrator
    calls["runner"] = runner
    return calls, integration_calls


@pytest.mark.parametrize("missing", ["pyFAI", "fabio"])
def test_missing_optional_dependency_returns_blocked_without_creating_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, missing: str
) -> None:
    source = tmp_path / "frame.edf"
    source.write_bytes(b"2d image")
    output = tmp_path / "not-created"
    real_import = importlib.import_module

    def fake_import(name: str, package: str | None = None):
        if name == missing:
            raise ModuleNotFoundError(f"No module named {missing}")
        if name == "pyFAI" or name == "fabio":
            return SimpleNamespace(__version__="mock")
        return real_import(name, package)

    monkeypatch.setattr(adapter.importlib, "import_module", fake_import)
    result = adapter.integrate_2d_frame(
        source,
        output,
        calibration={
            "dist": 0.2,
            "poni1": 0.01,
            "poni2": 0.01,
            "wavelength": 1.54e-10,
            "detector": "Explicit detector",
        },
    )

    assert result["status"] == "BLOCKED"
    assert result["engine"] == "pyfai"
    assert result["dependency"] == "pyFAI+fabio"
    assert result["install_extra"] == "xrd-2d"
    assert not output.exists()


def test_calibration_is_required_before_any_engine_import(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "frame.edf"
    source.write_bytes(b"2d image")
    output = tmp_path / "output"
    calls = []

    def forbidden_import(name: str, package: str | None = None):
        calls.append(name)
        raise AssertionError("the engine must not be imported before calibration validation")

    monkeypatch.setattr(adapter.importlib, "import_module", forbidden_import)
    with pytest.raises(ValueError, match="existing .poni file or complete explicit calibration"):
        adapter.integrate_2d_frame(source, output)

    assert calls == []
    assert not output.exists()


def test_single_frame_outputs_hashes_and_keeps_scientific_qc_unassessed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    files = _inputs(tmp_path)
    calls, integration_calls = _fake_runtime(monkeypatch)
    frame = files["frames"][0]
    output = tmp_path / "integrated"

    result = adapter.integrate_2d_frame(
        frame,
        output,
        poni_file=files["poni"],
        mask_file=files["mask"],
        dark_file=files["dark"],
        flat_file=files["flat"],
        polarization_factor=0.25,
        azimuth_range=(-45.0, 45.0),
        npt=3,
        runner=calls["runner"],
    )

    xy_path = Path(result["xy_path"])
    csv_path = Path(result["integration_csv"])
    report_path = Path(result["integration_report"])
    assert xy_path.name == "detector_frame_1_1d.xy"
    assert xy_path.is_file() and csv_path.is_file() and report_path.is_file()
    assert len(xy_path.read_text(encoding="utf-8").splitlines()) == 3
    assert "two_theta_deg [degree],intensity [counts],sigma [counts]" in csv_path.read_text(
        encoding="utf-8"
    )

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["scientific_qc"] == "not_assessed"
    assert report["real_sample"] == "not_provided"
    assert report["source_frame_sha256"] == _digest(frame)
    assert report["calibration_inputs"]["poni_file"] == _digest(files["poni"])
    assert report["calibration_inputs"]["mask_file"] == _digest(files["mask"])
    assert report["calibration_inputs"]["dark_file"] == _digest(files["dark"])
    assert report["calibration_inputs"]["flat_file"] == _digest(files["flat"])
    assert report["effective_geometry"]["wavelength_angstrom"] == pytest.approx(1.5406)
    assert report["pyfai_version"] == "mock-pyFAI-2026.1"
    assert report["fabio_version"] == "mock-fabio-2026.1"
    assert report["output_files_sha256"] == {
        xy_path.name: _digest(xy_path),
        csv_path.name: _digest(csv_path),
    }
    assert integration_calls[0]["azimuth_range"] == (-45.0, 45.0)
    assert integration_calls[0]["polarization_factor"] == 0.25
    assert len(calls["opened"]) == 4
    assert all(image.closed for _, image in calls["opened"])
    assert not any("nan" in line.lower() for line in xy_path.read_text().splitlines())


def test_complete_explicit_geometry_is_passed_to_pyfai(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    files = _inputs(tmp_path)
    calls, _ = _fake_runtime(monkeypatch)
    output = tmp_path / "geometry-output"
    geometry = {
        "dist": 0.25,
        "poni1": -0.002,
        "poni2": 0.003,
        "wavelength": 1.5406e-10,
        "detector": {"name": "Eiger", "config": {"pixel1": 75e-6, "pixel2": 75e-6}},
    }

    result = adapter.integrate_2d_frame(
        files["frames"][0],
        output,
        calibration=geometry,
        runner=calls["runner"],
    )

    received = calls["geometry"][0]
    assert received["dist"] == pytest.approx(0.25)
    assert received["poni1"] == pytest.approx(-0.002)
    assert received["wavelength"] == pytest.approx(1.5406e-10)
    assert received["detector"].name == "Eiger"
    report = json.loads(Path(result["integration_report"]).read_text(encoding="utf-8"))
    assert report["effective_geometry"]["poni1"] == pytest.approx(-0.002)
    assert report["effective_geometry"]["wavelength_angstrom"] == pytest.approx(1.5406)


def test_series_isolates_frames_and_passes_azimuth_range(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    files = _inputs(tmp_path, frames=2)
    calls, integration_calls = _fake_runtime(monkeypatch)
    output = tmp_path / "series"

    result = adapter.integrate_2d_series(
        files["frames"],
        output,
        poni_file=files["poni"],
        azimuth_range=(30.0, 120.0),
        runner=calls["runner"],
    )

    assert result["status"] == "completed"
    assert result["frame_count"] == 2
    frame_dirs = [Path(item["output_dir"]) for item in result["frames"]]
    assert len(set(frame_dirs)) == 2
    assert all(path.is_dir() for path in frame_dirs)
    assert all(Path(item["xy_path"]).is_file() for item in result["frames"])
    assert [call["azimuth_range"] for call in integration_calls] == [
        (30.0, 120.0),
        (30.0, 120.0),
    ]


def test_nonempty_output_directory_is_rejected_before_dependency_probe(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    files = _inputs(tmp_path)
    output = tmp_path / "existing"
    output.mkdir()
    marker = output / "keep.txt"
    marker.write_text("do not overwrite", encoding="utf-8")
    calls = []

    def forbidden_import(name: str, package: str | None = None):
        calls.append(name)
        raise AssertionError("output collision must be checked before dependency probing")

    monkeypatch.setattr(adapter.importlib, "import_module", forbidden_import)
    with pytest.raises(FileExistsError, match="non-empty output directory"):
        adapter.integrate_2d_series(
            files["frames"],
            output,
            poni_file=files["poni"],
        )

    assert calls == []
    assert marker.read_text(encoding="utf-8") == "do not overwrite"


def test_pyfai_backend_matches_diffraction_2d_protocol() -> None:
    assert isinstance(adapter.PyFAIBackend(), Diffraction2DReductionBackend)


@pytest.mark.parametrize("aggregation", ["sum", "mean"])
def test_backend_reduce_frames_returns_pattern_and_requires_explicit_aggregation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, aggregation: str
) -> None:
    files = _inputs(tmp_path, frames=2)
    calls, _ = _fake_runtime(monkeypatch)
    calibration = {"poni_file": files["poni"]}
    result = adapter.PyFAIBackend().reduce_frames(
        files["frames"], calibration,
        parameters={
            "output_dir": tmp_path / f"reduce-{aggregation}",
            "npt": 3, "aggregation": aggregation, "runner": calls["runner"],
        },
    )
    assert isinstance(result, XRDPatternData)
    expected = [200.0, 300.0, 240.0] if aggregation == "sum" else [100.0, 150.0, 120.0]
    assert list(result.y_values) == pytest.approx(expected)
    metadata = dict(result.metadata)
    assert metadata["aggregation"] == aggregation
    assert metadata["scientific_qc"] == "not_assessed"

    with pytest.raises(ValueError, match="multiple frames require explicit aggregation"):
        adapter.PyFAIBackend().reduce_frames(
            files["frames"], calibration,
            parameters={"output_dir": tmp_path / "missing-aggregation"},
        )


def test_backend_reduce_frames_rejects_mismatched_radial_axes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    files = _inputs(tmp_path, frames=2)
    _fake_runtime(monkeypatch)
    counter = {"index": 0}

    def changing_axis_runner(image_data, integrator, kwargs):
        del image_data, integrator, kwargs
        counter["index"] += 1
        axis = [10.0, 11.0, 12.0] if counter["index"] == 1 else [10.0, 11.5, 12.0]
        return {"radial": axis, "intensity": [100.0, 150.0, 120.0]}

    with pytest.raises(ValueError, match="multi-frame radial axes do not match"):
        adapter.PyFAIBackend().reduce_frames(
            files["frames"], {"poni_file": files["poni"]},
            parameters={
                "output_dir": tmp_path / "mismatched-axis", "npt": 3,
                "aggregation": "sum", "runner": changing_axis_runner,
            },
        )


@pytest.mark.parametrize("missing", ["pyFAI", "fabio"])
def test_backend_reduce_frames_propagates_missing_dependency_as_blocked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, missing: str
) -> None:
    files = _inputs(tmp_path)
    real_import = importlib.import_module

    def unavailable(name: str, package: str | None = None):
        if name == missing:
            raise ModuleNotFoundError(f"No module named {missing}")
        if name in {"pyFAI", "fabio"}:
            return SimpleNamespace(__version__="mock")
        return real_import(name, package)

    monkeypatch.setattr(adapter.importlib, "import_module", unavailable)
    result = adapter.PyFAIBackend().reduce_frames(
        files["frames"], {"poni_file": files["poni"]},
        parameters={"output_dir": tmp_path / "blocked"},
    )
    assert isinstance(result, dict)
    assert result["status"] == "BLOCKED"
    assert result["engine"] == "pyfai"
    assert not (tmp_path / "blocked").exists()


def test_backend_single_frame_returns_xrd_pattern_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    files = _inputs(tmp_path)
    calls, _ = _fake_runtime(monkeypatch)
    result = adapter.PyFAIBackend().reduce_frames(
        files["frames"], {"poni_file": files["poni"]},
        parameters={
            "output_dir": tmp_path / "single-frame-reduced",
            "npt": 3, "runner": calls["runner"],
        },
    )
    assert isinstance(result, XRDPatternData)
    assert list(result.x_values) == pytest.approx([10.0, 11.0, 12.0])
    assert list(result.y_values) == pytest.approx([100.0, 150.0, 120.0])
    assert dict(result.metadata)["aggregation"] == "single_frame"
