from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest


def _write_profile(path: Path) -> Path:
    rows = [
        {"two_theta_deg": 10.0, "y_obs": 12.0, "y_calc": 11.0, "y_bkg": 2.0, "y_diff": 1.0},
        {"two_theta_deg": 11.0, "y_obs": 18.0, "y_calc": 17.0, "y_bkg": 2.2, "y_diff": 1.0},
        {"two_theta_deg": 12.0, "y_obs": 35.0, "y_calc": 34.0, "y_bkg": 2.4, "y_diff": 1.0},
        {"two_theta_deg": 13.0, "y_obs": 21.0, "y_calc": 20.0, "y_bkg": 2.6, "y_diff": 1.0},
        {"two_theta_deg": 14.0, "y_obs": 13.0, "y_calc": 12.0, "y_bkg": 2.8, "y_diff": 1.0},
    ]
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def _skip_without_plotting_font() -> None:
    pytest.importorskip("matplotlib")
    from data_analysis import xrd_plotting

    try:
        profile, _ = xrd_plotting._load_style()
        from data_analysis.figure_style import resolve_font_family

        resolve_font_family(profile)
    except (ImportError, OSError, ValueError) as exc:
        pytest.skip(f"no authorised Arial/Liberation Sans/DejaVu Sans font: {exc}")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_missing_matplotlib_returns_blocked_without_creating_output(monkeypatch, tmp_path: Path):
    from data_analysis import xrd_plotting

    original_import = xrd_plotting.importlib.import_module

    def missing_matplotlib(name: str, package: str | None = None):
        if name == "matplotlib" or name.startswith("matplotlib."):
            raise ModuleNotFoundError("simulated missing matplotlib")
        return original_import(name, package)

    monkeypatch.setattr(xrd_plotting.importlib, "import_module", missing_matplotlib)
    output = tmp_path / "must_not_be_created"
    result = xrd_plotting.plot_rietveld_fit(tmp_path / "not-read.csv", output)
    assert result["status"] == "BLOCKED"
    assert result["engine"] == "matplotlib"
    assert result["dependency"] == "matplotlib"
    assert result["install_extra"] == "plotting"
    assert not output.exists()


def test_rietveld_plot_exports_provenance_and_two_phase_ticks(tmp_path: Path):
    _skip_without_plotting_font()
    from PIL import Image
    from data_analysis.xrd_plotting import plot_rietveld_fit

    profile = _write_profile(tmp_path / "calculated_profile.csv")
    report = tmp_path / "refinement_report.json"
    report.write_text(
        json.dumps({
            "wavelength_angstrom": 1.5406,
            "fit_statistics": {"rwp_pct": 8.12, "rexp_pct": 6.75, "gof": 1.2},
        }),
        encoding="utf-8",
    )
    output = tmp_path / "plots"
    result = plot_rietveld_fit(
        profile,
        output,
        refinement_report_json=report,
        bragg_positions={"phase-alpha": [10.2, 12.1], "phase-beta": [11.4, 13.2]},
    )

    expected = {
        "xrd_rietveld_fit.png",
        "xrd_rietveld_fit.svg",
        "source_data.csv",
        "figure_manifest.json",
    }
    assert {path.name for path in output.iterdir()} == expected
    for name in expected:
        assert (output / name).is_file()
        assert (output / name).stat().st_size > 0

    with Image.open(output / "xrd_rietveld_fit.png") as image:
        assert image.format == "PNG"
        assert image.size[0] > 1000 and image.size[1] > 500
        assert image.info.get("dpi")
        assert all(abs(float(value) - 600) <= 0.1 for value in image.info["dpi"])

    manifest = json.loads((output / "figure_manifest.json").read_text(encoding="utf-8"))
    assert manifest["preset_name"] == "xrd_rietveld_fit"
    assert manifest["export"]["png_dpi"] == 600
    assert manifest["typography"]["body_pt"] == 8.0
    assert manifest["axis_metadata"]["x"]["unit"] == "degree"
    assert manifest["axis_metadata"]["y"]["unit"] == "counts"
    assert manifest["bragg_tick_count"] == 4
    assert set(manifest["bragg_phases"]) == {"phase-alpha", "phase-beta"}
    assert manifest["inputs"][0]["sha256"] == _sha256(profile)
    assert manifest["outputs"]["png"]["sha256"] == _sha256(output / "xrd_rietveld_fit.png")
    assert manifest["outputs"]["svg"]["sha256"] == _sha256(output / "xrd_rietveld_fit.svg")
    assert manifest["outputs"]["source_data_csv"]["sha256"] == _sha256(output / "source_data.csv")
    assert len(result["output_sha256"]) == 4
    assert result["output_sha256"]["figure_manifest_json"] == _sha256(output / "figure_manifest.json")

    with (output / "source_data.csv").open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        header = set(reader.fieldnames or [])
        rows = list(reader)
    assert {
        "record_type",
        "phase_name",
        "two_theta_deg [degree]",
        "y_obs [counts]",
        "y_calc [counts]",
        "y_bkg [counts]",
        "y_diff [counts]",
        "residual_obs_minus_calc [counts]",
        "bragg_tick_ymin [relative]",
        "bragg_tick_ymax [relative]",
    }.issubset(header)
    assert sum(row["record_type"] == "profile" for row in rows) == 5
    assert sum(row["record_type"] == "bragg_tick" for row in rows) == 4


def test_rietveld_plot_auto_loads_adjacent_bragg_positions(tmp_path: Path):
    _skip_without_plotting_font()
    from data_analysis.xrd_plotting import plot_rietveld_fit

    refinement_dir = tmp_path / "refinement"
    refinement_dir.mkdir()
    profile = _write_profile(refinement_dir / "calculated_profile.csv")
    bragg_path = refinement_dir / "bragg_positions.json"
    bragg_path.write_text(
        json.dumps({"MnO": [10.5, 12.5], "minor-phase": [13.2]}),
        encoding="utf-8",
    )
    output = tmp_path / "auto-bragg-plots"
    result = plot_rietveld_fit(profile, output)

    assert result["bragg_tick_count"] == 3
    assert result["warnings"] == []
    manifest = json.loads((output / "figure_manifest.json").read_text(encoding="utf-8"))
    bragg_record = next(item for item in manifest["inputs"] if item["role"] == "bragg_positions")
    assert bragg_record["path"] == str(bragg_path.resolve())
    assert bragg_record["sha256"] == _sha256(bragg_path)


def test_unmatched_peak_prominence_filters_background_maxima():
    from data_analysis.xrd_plotting import _find_unmatched_peaks

    x = [10.0, 11.0, 12.0, 13.0, 14.0]
    y = [1.0, 3.0, 9.0, 3.0, 1.0]
    candidates = [{"peaks": [{"two_theta_deg": 40.0}]}]
    unfiltered = _find_unmatched_peaks(x, y, candidates, None, [])
    filtered = _find_unmatched_peaks(
        x, y, candidates, None, [], min_prominence=5.0
    )
    excluded = _find_unmatched_peaks(
        x, y, candidates, None, [], min_prominence=9.0
    )
    assert [item["two_theta_deg"] for item in unfiltered] == [12.0]
    assert [item["two_theta_deg"] for item in filtered] == [12.0]
    assert excluded == []


def test_phase_comparison_marks_unmatched_peaks_and_candidate_only_status(tmp_path: Path):
    _skip_without_plotting_font()
    from data_analysis.xrd_plotting import plot_phase_comparison

    pattern = {
        "x_values": [10.0, 11.0, 12.0, 13.0, 14.0, 15.0],
        "y_values": [1.0, 2.0, 8.0, 1.0, 5.0, 1.0],
        "unmatched_peaks": [
            {"two_theta_deg": 12.0, "intensity": 8.0},
            {"two_theta_deg": 14.0, "intensity": 5.0},
        ],
    }
    candidates = [
        {
            "phase_name": "candidate-A",
            "peaks": [
                {"two_theta_deg": 10.0, "relative_intensity": 100.0},
                {"two_theta_deg": 11.5, "relative_intensity": 42.0},
            ],
        },
        {
            "phase_name": "candidate-B",
            "peaks": [
                {"two_theta_deg": 10.5, "relative_intensity": 100.0},
                {"two_theta_deg": 15.0, "relative_intensity": 65.0},
            ],
        },
    ]
    output = tmp_path / "phase-plots"
    result = plot_phase_comparison(
        pattern,
        candidates,
        output,
        wavelength_angstrom=1.5406,
    )
    assert (output / "xrd_phase_comparison.png").stat().st_size > 0
    assert (output / "xrd_phase_comparison.svg").stat().st_size > 0
    manifest = json.loads((output / "figure_manifest.json").read_text(encoding="utf-8"))
    assert manifest["candidate_reference"] == "candidate reference only, not confirmed"
    assert manifest["unmatched_peak_count"] == 2
    assert manifest["axis_metadata"]["x"]["unit"] == "degree"
    assert [item["two_theta_deg"] for item in manifest["unmatched_peaks"]] == [12.0, 14.0]
    assert result["candidate_reference"] == "candidate reference only, not confirmed"
    with (output / "source_data.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    unmatched_rows = [row for row in rows if row["record_type"] == "unmatched_experimental_peak"]
    assert [float(row["two_theta_deg [degree]"]) for row in unmatched_rows] == [12.0, 14.0]
    stick_rows = [row for row in rows if row["record_type"] == "candidate_stick"]
    assert len(stick_rows) == 4
    assert all(row["stick_baseline [relative]"] != "" for row in stick_rows)
    assert all(row["stick_top [relative]"] != "" for row in stick_rows)
    assert len([row for row in rows if row["record_type"] == "candidate_baseline"]) == 4
    assert result["output_sha256"]["figure_manifest_json"] == _sha256(output / "figure_manifest.json")


def test_existing_outputs_are_never_overwritten(tmp_path: Path):
    _skip_without_plotting_font()
    from data_analysis.xrd_plotting import plot_rietveld_fit

    profile = _write_profile(tmp_path / "calculated_profile.csv")
    output = tmp_path / "existing"
    output.mkdir()
    manifest = output / "figure_manifest.json"
    manifest.write_text('{"owner":"keep"}\n', encoding="utf-8")
    before = manifest.read_bytes()
    with pytest.raises(FileExistsError, match="figure_manifest.json"):
        plot_rietveld_fit(profile, output)
    assert manifest.read_bytes() == before
    assert sorted(path.name for path in output.iterdir()) == ["figure_manifest.json"]


def test_xrd_publication_presets_are_registered_and_complete():
    root = Path(__file__).resolve().parents[1]
    payload = json.loads((root / "registries" / "plot_presets.json").read_text(encoding="utf-8"))
    assert payload["schema_version"] == "1.0.0"
    presets = payload["presets"]
    assert {
        "xrd_rietveld_fit",
        "xrd_phase_comparison",
    }.issubset(presets)
    rietveld = presets["xrd_rietveld_fit"]
    assert rietveld["operation_id"] == "xrd.rietveld.fit"
    assert rietveld["required_columns"] == [
        "two_theta_deg", "y_obs", "y_calc", "y_bkg", "y_diff"
    ]
    phase = presets["xrd_phase_comparison"]
    assert phase["operation_id"] == "xrd.phase.comparison"
    assert phase["candidate_status"] == "candidate_reference_only"
    assert phase["unmatched_peak_tolerance_deg"] == pytest.approx(0.15)
