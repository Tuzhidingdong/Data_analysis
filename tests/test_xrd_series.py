from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import pytest

from data_analysis import xrd_series


def _pattern_file(path: Path, *, center: float = 28.5) -> Path:
    rows = ["two_theta_deg,intensity"]
    for index in range(801):
        angle = 24.0 + index * 0.02
        intensity = 10.0 + 90.0 * math.exp(-((angle - center) / 0.08) ** 2)
        rows.append(f"{angle:.4f},{intensity:.12g}")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


def _sample_specs(
    tmp_path: Path,
    ids: tuple[str, ...] = ("sample_A", "sample_B", "sample_C"),
):
    specs = []
    for index, sample_id in enumerate(ids):
        source = _pattern_file(
            tmp_path / f"arbitrary_input_{index}.xy",
            center=28.3 + index * 0.1,
        )
        specs.append(
            {
                "sample_id": sample_id,
                "pattern_path": source,
                "wavelength_angstrom": 1.5406,
                "geometry": "Bragg-Brentano",
                "parameters": {"background": "none", "run_tag": f"run-{index}"},
            }
        )
    return specs


def test_batch_isolates_three_samples_and_records_blocked_and_failed(
    tmp_path: Path,
):
    specs = _sample_specs(tmp_path)
    output = tmp_path / "batch-output"

    def runner(spec, sample_output_dir):
        marker = sample_output_dir / "sample_marker.txt"
        marker.write_text(spec["sample_id"], encoding="utf-8")
        if spec["sample_id"] == "sample_B":
            return {
                "status": "BLOCKED",
                "reason": "optional backend missing",
                "warnings": ["backend unavailable"],
            }
        if spec["sample_id"] == "sample_C":
            raise RuntimeError("isolated sample failure")
        return {
            "status": "completed",
            "key_metrics": {"peak_count": 4},
            "warnings": [],
        }

    result = xrd_series.run_batch_xrd_workflow(
        specs, output, sample_runner=runner
    )
    assert result["status"] == "partial"
    assert [item["status"] for item in result["samples"]] == [
        "completed",
        "BLOCKED",
        "failed",
    ]
    assert {item.name for item in output.iterdir() if item.is_dir()} == {
        "sample_A",
        "sample_B",
        "sample_C",
    }
    markers = [
        (output / sample_id / "sample_marker.txt").read_text(encoding="utf-8")
        for sample_id in ("sample_A", "sample_B", "sample_C")
    ]
    assert markers == ["sample_A", "sample_B", "sample_C"]
    assert (
        output / "sample_A" / "sample_marker.txt"
        != output / "sample_B" / "sample_marker.txt"
    )
    manifest = json.loads(
        (output / "batch_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["scientific_qc"] == "not_assessed"
    assert all(len(item["input_sha256"]) == 64 for item in manifest["samples"])
    with (output / "batch_summary.csv").open(
        encoding="utf-8", newline=""
    ) as stream:
        rows = list(csv.DictReader(stream))
    assert [row["status"] for row in rows] == [
        "completed",
        "BLOCKED",
        "failed",
    ]
    assert all(row["scientific_qc"] == "not_assessed" for row in rows)
    assert rows[1]["error"] == "optional backend missing"
    assert manifest["status"] == "partial"
    assert manifest["samples"][0]["runner_result"]["status"] == "completed"
    assert "isolated sample failure" in rows[2]["error"]


def test_batch_refuses_case_insensitive_duplicates_and_unsafe_ids(
    tmp_path: Path,
):
    source = _pattern_file(tmp_path / "scan.xy")
    base = {
        "pattern_path": source,
        "wavelength_angstrom": 1.5406,
        "geometry": "transmission",
        "parameters": {},
    }
    with pytest.raises(ValueError, match="duplicate sample_id"):
        xrd_series.run_batch_xrd_workflow(
            [{"sample_id": "Cu-A", **base}, {"sample_id": "cu-a", **base}],
            tmp_path / "duplicate-output",
        )
    for invalid in ("../bad", "a/b", "a\\b", "has space", "bad..id"):
        with pytest.raises(ValueError, match="unsafe sample_id"):
            xrd_series.run_batch_xrd_workflow(
                [{"sample_id": invalid, **base}],
                tmp_path / f"output-{len(invalid)}",
            )


def test_batch_requires_explicit_metadata_and_refuses_existing_output(
    tmp_path: Path,
):
    source = _pattern_file(tmp_path / "scan.xy")
    spec = {
        "sample_id": "sample-1",
        "pattern_path": source,
        "wavelength_angstrom": 1.5406,
        "geometry": "Debye-Scherrer",
        "parameters": {},
    }
    existing = tmp_path / "already-there"
    existing.mkdir()
    with pytest.raises(FileExistsError):
        xrd_series.run_batch_xrd_workflow([spec], existing)
    missing = dict(spec)
    missing.pop("wavelength_angstrom")
    with pytest.raises(ValueError, match="wavelength_angstrom"):
        xrd_series.run_batch_xrd_workflow(
            [missing], tmp_path / "missing-meta"
        )


def _synthetic_frames() -> list[dict[str, object]]:
    x = [27.5 + index * 0.01 for index in range(801)]
    frames = []
    for frame_index in range(5):
        main_center = 28.5 - frame_index * 0.02
        y = [
            10.0 + 100.0 * math.exp(-((angle - main_center) / 0.07) ** 2)
            for angle in x
        ]
        if frame_index >= 2:
            y = [
                value + 75.0 * math.exp(-((angle - 32.5) / 0.08) ** 2)
                for angle, value in zip(x, y)
            ]
        if frame_index < 2:
            y = [
                value + 65.0 * math.exp(-((angle - 34.5) / 0.07) ** 2)
                for angle, value in zip(x, y)
            ]
        frames.append(
            {
                "frame_id": f"frame-{frame_index + 1}",
                "state_value": 300.0 + 25.0 * frame_index,
                "x_values": x,
                "y_values": y,
            }
        )
    return frames


_ROIS = [
    {"label": "main_peak", "two_theta_min": 28.0, "two_theta_max": 29.0},
    {"label": "emerging_peak", "two_theta_min": 32.0, "two_theta_max": 33.0},
    {"label": "vanishing_peak", "two_theta_min": 34.0, "two_theta_max": 35.0},
]


def test_analyze_five_frame_series_tracks_shift_d_spacing_and_candidate_event(
    tmp_path: Path,
):
    output = tmp_path / "series-output"
    result = xrd_series.analyze_xrd_series(
        _synthetic_frames(),
        output,
        wavelength_angstrom=1.5406,
        state_variable="temperature",
        state_unit="K",
        roi_windows=_ROIS,
        instrument_profile_calibrated=False,
    )
    report = result["report"]
    main_rows = [
        item
        for frame in report["frames"]
        for item in frame["roi_metrics"]
        if item["roi_label"] == "main_peak"
    ]
    assert len(main_rows) == 5
    assert main_rows[0]["delta_two_theta_deg"] == pytest.approx(0.0, abs=1e-12)
    assert main_rows[-1]["delta_two_theta_deg"] == pytest.approx(
        -0.08, abs=0.002
    )
    expected_d0 = 1.5406 / (
        2 * math.sin(math.radians(main_rows[0]["two_theta_deg"] / 2))
    )
    expected_d4 = 1.5406 / (
        2 * math.sin(math.radians(main_rows[-1]["two_theta_deg"] / 2))
    )
    assert main_rows[-1]["d_spacing_angstrom"] == pytest.approx(
        expected_d4, rel=1e-12
    )
    assert main_rows[-1]["delta_d_over_d0"] == pytest.approx(
        (expected_d4 - expected_d0) / expected_d0, rel=1e-10
    )
    assert main_rows[-1]["delta_apparent_fwhm_over_fwhm0"] == pytest.approx(
        0.0, abs=0.01
    )
    new_peak_events = [
        event
        for event in report["transition_events"]
        if event["roi_label"] == "emerging_peak"
        and event["event_type"] == "new_peak_appeared"
    ]
    assert new_peak_events
    assert new_peak_events[0]["frame_id"] == "frame-3"
    assert new_peak_events[0]["event_status"] == "candidate_event"
    vanished = [
        event
        for event in report["transition_events"]
        if event["roi_label"] == "vanishing_peak"
        and event["event_type"] == "previous_peak_disappeared"
    ]
    assert vanished and vanished[0]["frame_id"] == "frame-3"
    assert vanished[0]["event_status"] == "candidate_event"
    assert report["scientific_qc"] == "not_assessed"
    assert any("表观 FWHM 相对变化" in warning for warning in report["warnings"])
    assert all(
        item["apparent_fwhm_deg"] is None or item["apparent_fwhm_deg"] > 0
        for frame in report["frames"]
        for item in frame["roi_metrics"]
    )
    on_disk = json.loads(
        (output / "series_report.json").read_text(encoding="utf-8")
    )
    assert on_disk["scientific_qc"] == "not_assessed"
    assert all(
        len(frame["input"]["sha256"]) == 64 for frame in on_disk["frames"]
    )
    assert (output / "series_tracking.csv").is_file()


def test_series_requires_wavelength_state_and_refuses_existing_output(
    tmp_path: Path,
):
    frames = _synthetic_frames()
    with pytest.raises(ValueError, match="wavelength_angstrom"):
        xrd_series.analyze_xrd_series(
            frames,
            tmp_path / "no-wavelength",
            state_variable="temperature",
            state_unit="K",
            roi_windows=_ROIS,
        )
    with pytest.raises(ValueError, match="state_variable"):
        xrd_series.analyze_xrd_series(
            frames,
            tmp_path / "no-state",
            wavelength_angstrom=1.5406,
            state_unit="K",
            roi_windows=_ROIS,
        )
    existing = tmp_path / "existing-series"
    existing.mkdir()
    with pytest.raises(FileExistsError):
        xrd_series.analyze_xrd_series(
            frames,
            existing,
            wavelength_angstrom=1.5406,
            state_variable="temperature",
            state_unit="K",
            roi_windows=_ROIS,
        )


def test_series_rejects_frame_wavelength_conflict(tmp_path: Path):
    frames = _synthetic_frames()
    frames[2]["wavelength_angstrom"] = 1.0
    with pytest.raises(ValueError, match="conflicts"):
        xrd_series.analyze_xrd_series(
            frames,
            tmp_path / "wavelength-conflict",
            wavelength_angstrom=1.5406,
            state_variable="temperature",
            state_unit="K",
            roi_windows=_ROIS,
        )


def test_heatmap_missing_matplotlib_is_blocked_without_disk_side_effects(
    tmp_path: Path,
    monkeypatch,
):
    analysis = {
        "report": {"state_variable": "temperature", "state_unit": "K"},
        "_plot_data": [],
    }
    real_import_module = xrd_series.importlib.import_module

    def unavailable(name, *args, **kwargs):
        if name == "matplotlib" or name.startswith("matplotlib."):
            raise ModuleNotFoundError("matplotlib is unavailable")
        return real_import_module(name, *args, **kwargs)

    monkeypatch.setattr(xrd_series.importlib, "import_module", unavailable)
    output = tmp_path / "not-created"
    result = xrd_series.plot_xrd_series_heatmap(analysis, output)
    assert result["status"] == "BLOCKED"
    assert not output.exists()


def test_heatmap_exports_four_files_when_matplotlib_is_available(
    tmp_path: Path,
):
    pytest.importorskip("matplotlib")
    result = xrd_series.analyze_xrd_series(
        _synthetic_frames(),
        tmp_path / "series",
        wavelength_angstrom=1.5406,
        state_variable="temperature",
        state_unit="K",
        roi_windows=_ROIS,
    )
    output = tmp_path / "heatmap"
    figure = xrd_series.plot_xrd_series_heatmap(result, output)
    assert figure["status"] == "completed"
    assert figure["dpi"] == 600
    assert {path.name for path in output.iterdir()} == {
        "xrd_series_heatmap.png",
        "xrd_series_heatmap.svg",
        "source_data.csv",
        "figure_manifest.json",
    }
    manifest = json.loads(
        (output / "figure_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["export"]["png_dpi"] == 600
    assert manifest["scientific_qc"] == "not_assessed"


@pytest.mark.parametrize(
    "state_values",
    [
        [300.0, 350.0, 325.0, 375.0, 400.0],
        [300.0, 325.0, 325.0, 350.0, 375.0],
    ],
)
def test_heatmap_uses_frame_index_for_non_monotonic_or_repeated_state_values(
    tmp_path: Path, state_values: list[float]
):
    pytest.importorskip("matplotlib")
    frames = _synthetic_frames()
    for frame, value in zip(frames, state_values):
        frame["state_value"] = value
    result = xrd_series.analyze_xrd_series(
        frames, tmp_path / "series", wavelength_angstrom=1.5406,
        state_variable="temperature", state_unit="K", roi_windows=_ROIS,
    )
    output = tmp_path / "heatmap"
    xrd_series.plot_xrd_series_heatmap(
        result, output, title="Thermal cycle", intensity_unit="a.u."
    )
    manifest = json.loads(
        (output / "figure_manifest.json").read_text(encoding="utf-8")
    )
    y_axis = manifest["axis_metadata"]["y"]
    assert y_axis["mode"] == "frame_index"
    assert y_axis["tick_positions"] == [0, 1, 2, 3, 4]
    assert y_axis["tick_labels"] == [str(value) for value in state_values]
    assert manifest["axis_metadata"]["colour"]["unit"] == "a.u."
    assert manifest["export"]["title"] == "Thermal cycle"


def test_heatmap_keeps_strictly_decreasing_state_axis_and_default_title_is_empty(
    tmp_path: Path,
):
    pytest.importorskip("matplotlib")
    frames = _synthetic_frames()
    for index, frame in enumerate(frames):
        frame["state_value"] = 500.0 - index * 25.0
    result = xrd_series.analyze_xrd_series(
        frames, tmp_path / "series", wavelength_angstrom=1.5406,
        state_variable="temperature", state_unit="K", roi_windows=_ROIS,
    )
    output = tmp_path / "heatmap"
    xrd_series.plot_xrd_series_heatmap(result, output)
    manifest = json.loads(
        (output / "figure_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["axis_metadata"]["y"]["mode"] == "state_value"
    assert manifest["axis_metadata"]["y"]["tick_labels"] is None
    assert manifest["export"]["title"] is None
