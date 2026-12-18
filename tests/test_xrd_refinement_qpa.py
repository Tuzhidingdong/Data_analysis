from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path

import pytest

from data_analysis import xrd_diagnostics
from data_analysis.xrd_refinement import refine_xrd
from data_analysis.xrd_qpa import NO_STANDARD_WARNING, quantitative_phase_analysis


def _inputs(tmp_path: Path) -> tuple[Path, Path]:
    profile = tmp_path / "observed.xy"
    profile.write_text("10 100\n11 150\n12 90\n13 110\n", encoding="utf-8")
    cif = tmp_path / "phase.cif"
    cif.write_text(
        "data_phase\n_space_group_name_H-M_alt 'P 21/c'\n_cell_length_a 5.1\n",
        encoding="utf-8",
    )
    return profile, cif


def _fake_runner(request, refinement_dir: Path):
    project = refinement_dir / "project.gpx"
    project.write_bytes(b"mock-gsas2-project-readable-placeholder")
    cif = refinement_dir / "phase_refined.cif"
    cif.write_text(
        "data_phase\n_space_group_name_H-M_alt 'P 21/c'\n_cell_length_a 5.1\n",
        encoding="utf-8",
    )
    profile = {
        "two_theta_deg": [10.0, 11.0, 12.0, 13.0, 14.0],
        "y_obs": [10.0, 20.0, 30.0, 20.0, 10.0],
        "y_calc": [9.0, 19.0, 29.0, 19.0, 9.0],
        "y_bkg": [1.0, 1.0, 1.0, 1.0, 1.0],
        "y_diff": [1.0, 1.0, 1.0, 1.0, 1.0],
    }
    profile_path = refinement_dir / "calculated_profile.csv"
    with profile_path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        columns = ["two_theta_deg", "y_obs", "y_calc", "y_bkg", "y_diff"]
        writer.writerow(columns)
        writer.writerows(zip(*(profile[key] for key in columns)))
    return {
        "stage_results": [
            {"stage_name": stage["stage_name"], "r_wp": 8.2, "r_exp": 5.1, "gof": 1.61, "converged": True}
            for stage in request["stages"]
        ],
        "phase_fractions": [{
            "phase_name": "phase", "weight_fraction": 1.0,
            "weight_fraction_esd": 0.015, "cif_path": str(cif),
            "space_group": "P 21/c", "cell": [5.1, 5.2, 7.0, 90.0, 92.0, 90.0],
        }],
        "profile": profile,
        "profile_path": str(profile_path),
        "project_path": str(project),
        "cells_before": {"phase": [5.1, 5.2, 7.0, 90.0, 92.0, 90.0]},
        "cells_after": {"phase": [5.1, 5.2, 7.0, 90.0, 92.0, 90.0]},
        "parameters": {"Biso": 0.2},
        "march_dollase": {"phase": 1.0},
    }


def _run(tmp_path: Path, *, runner=_fake_runner, **kwargs):
    profile, cif = _inputs(tmp_path)
    defaults = {
        "wavelength_angstrom": 1.5406,
        "geometry": "bragg_brentano",
        "method": "rietveld",
        "profile_mode": "balanced",
        "runner": runner,
    }
    defaults.update(kwargs)
    return refine_xrd(profile, [cif], tmp_path / "out", **defaults)


def test_missing_gsas2_returns_standard_blocked(monkeypatch, tmp_path: Path):
    from data_analysis.xrd_backends import gsas2_adapter

    def unavailable(_path=None):
        raise ModuleNotFoundError("No module named 'GSASII'")

    monkeypatch.setattr(gsas2_adapter, "_resolve_scriptable", unavailable)
    profile, cif = _inputs(tmp_path)
    result = refine_xrd(
        profile, [cif], tmp_path / "blocked", wavelength_angstrom=1.5406,
        geometry="debye_scherrer", profile_mode="fast",
    )
    assert result == {
        "status": "BLOCKED",
        "engine": "gsas2",
        "dependency": "GSAS-II",
        "install_extra": "xrd-gsas2",
        "reason": "No module named 'GSASII'",
        "reason_code": "tool_unavailable",
        "dependency_install": "python -m pip install -e '.[xrd-gsas2]'",
    }
    assert not (tmp_path / "blocked").exists()


def test_high_accuracy_requires_instrument_profile(tmp_path: Path):
    profile, cif = _inputs(tmp_path)
    with pytest.raises(ValueError, match=r"\.instprm"):
        refine_xrd(
            profile, [cif], tmp_path / "high", wavelength_angstrom=1.5406,
            geometry="debye_scherrer", profile_mode="high_accuracy",
            runner=_fake_runner,
        )
    assert not (tmp_path / "high").exists()


def test_mocked_staged_refinement_qpa_outputs_hashes_and_science_boundary(tmp_path: Path):
    captured = {}

    def runner(request, refinement_dir):
        captured["stages"] = request["stages"]
        return _fake_runner(request, refinement_dir)

    result = _run(tmp_path, runner=runner)
    assert result["status"] == "completed"
    root = tmp_path / "out"
    refinement = root / "refinement"
    required = [
        refinement / "project.gpx",
        refinement / "refined_structure.cif",
        refinement / "calculated_profile.csv",
        root / "refinement_report.json",
        root / "phase_fractions.csv",
        root / "qpa_report.json",
        root / "refinement_diagnostics.json",
    ]
    assert all(path.is_file() for path in required)
    with (refinement / "calculated_profile.csv").open(encoding="utf-8", newline="") as stream:
        assert next(csv.reader(stream)) == ["two_theta_deg", "y_obs", "y_calc", "y_bkg", "y_diff"]
    report = json.loads((root / "refinement_report.json").read_text(encoding="utf-8"))
    assert [stage["stage_name"] for stage in report["stages"]] == [
        "scale_background", "zero_displacement_lattice", "profile_broadening",
        "isotropic_displacement_and_texture",
    ]
    assert "Instrument Parameters" not in captured["stages"][1]
    assert captured["stages"][2]["Instrument Parameters"] == ["W"]
    for key in ("project_gpx", "refined_structure_cif", "calculated_profile_csv", "phase_fractions_csv", "qpa_report_json", "refinement_diagnostics_json"):
        item = report["artifacts"][key]
        actual = hashlib.sha256((root / item["path"]).read_bytes()).hexdigest()
        assert item["sha256"] == actual
    qpa = json.loads((root / "qpa_report.json").read_text(encoding="utf-8"))
    assert qpa["normalization_basis"] == "crystalline_phases_only"
    assert qpa["amorphous_content_assessed"] is False
    assert qpa["internal_standard_artifact"] is None
    assert NO_STANDARD_WARNING in qpa["warnings"]
    diagnostics = json.loads((root / "refinement_diagnostics.json").read_text(encoding="utf-8"))
    assert diagnostics["converged"] is True
    assert diagnostics["diagnostic_status"] == "review_required"
    assert diagnostics["scientific_qc"] == "not_assessed"
    assert diagnostics["convergence_is_not_scientific_validation"] is True


def test_uncalibrated_defaults_lock_zero_and_release_only_w(tmp_path: Path):
    captured = {}

    def runner(request, refinement_dir):
        captured["stages"] = request["stages"]
        return _fake_runner(request, refinement_dir)

    result = _run(tmp_path, runner=runner)
    lattice = next(
        stage for stage in captured["stages"]
        if stage["stage_name"] == "zero_displacement_lattice"
    )
    broadening = next(
        stage for stage in captured["stages"]
        if stage["stage_name"] == "profile_broadening"
    )
    assert "Instrument Parameters" not in lattice
    assert lattice["Sample Parameters"] == ["Shift"]
    assert broadening["Instrument Parameters"] == ["W"]
    assert result["report"]["refinement_options"]["refine_zero"] is False


def test_calibrated_auto_and_explicit_profile_broadening_modes(tmp_path: Path):
    profile, cif = _inputs(tmp_path)
    instrument = tmp_path / "calibrated.instprm"
    instrument.write_text("calibrated instrument profile\\n", encoding="utf-8")
    calibrated_capture = {}

    def calibrated_runner(request, refinement_dir):
        calibrated_capture["stages"] = request["stages"]
        return _fake_runner(request, refinement_dir)

    calibrated = refine_xrd(
        profile,
        [cif],
        tmp_path / "calibrated",
        wavelength_angstrom=1.5406,
        geometry="bragg_brentano",
        instrument_profile_path=instrument,
        instrument_profile_calibrated=True,
        runner=calibrated_runner,
    )
    assert calibrated["status"] == "completed"
    lattice = calibrated_capture["stages"][1]
    broadening = calibrated_capture["stages"][2]
    assert lattice["Instrument Parameters"] == ["Zero"]
    assert broadening["Instrument Parameters"] == ["U", "V", "W", "X", "Y"]

    single_x_capture = {}

    def single_x_runner(request, refinement_dir):
        single_x_capture["stages"] = request["stages"]
        return _fake_runner(request, refinement_dir)

    single_x = refine_xrd(
        profile,
        [cif],
        tmp_path / "single-x",
        wavelength_angstrom=1.5406,
        geometry="bragg_brentano",
        profile_broadening_mode="single_x",
        runner=single_x_runner,
    )
    assert single_x["status"] == "completed"
    assert single_x_capture["stages"][2]["Instrument Parameters"] == ["X"]


def test_zero_shift_cell_ablation_switches_and_warning(tmp_path: Path):
    profile, cif = _inputs(tmp_path)
    captured = {}

    def runner(request, refinement_dir):
        captured["stages"] = request["stages"]
        return _fake_runner(request, refinement_dir)

    result = refine_xrd(
        profile,
        [cif],
        tmp_path / "ablation",
        wavelength_angstrom=1.5406,
        geometry="bragg_brentano",
        refine_zero=True,
        lock_shift=False,
        lock_cell=True,
        runner=runner,
    )
    lattice = captured["stages"][1]
    assert lattice["Instrument Parameters"] == ["Zero"]
    assert lattice["Sample Parameters"] == ["Shift"]
    assert "cell" not in lattice
    assert any("nearly collinear" in warning for warning in result["report"]["warnings"])


def test_initial_shift_is_forwarded_to_engine_request(tmp_path: Path):
    captured = {}

    def runner(request, refinement_dir):
        captured.update(request)
        return _fake_runner(request, refinement_dir)

    _run(tmp_path, runner=runner, initial_shift=-0.37)
    assert captured["initial_shift"] == pytest.approx(-0.37)
    assert captured["stages"][1]["Sample Parameters"] == ["Shift"]


def test_low_calculated_peak_coverage_adds_retry_warning(tmp_path: Path):
    def weak_fit_runner(request, refinement_dir):
        result = _fake_runner(request, refinement_dir)
        profile_path = Path(result["profile_path"])
        with profile_path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        for row in rows:
            row["y_calc"] = row["y_bkg"]
        with profile_path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        return result

    result = _run(tmp_path, runner=weak_fit_runner)
    assert any("--initial-shift" in warning for warning in result["report"]["warnings"])
    assert result["report"]["scientific_qc"] == "not_assessed"


def test_fast_and_high_accuracy_stage_semantics(tmp_path: Path):
    profile, cif = _inputs(tmp_path)
    fast = refine_xrd(
        profile, [cif], tmp_path / "fast", wavelength_angstrom=1.5406,
        geometry="debye_scherrer", profile_mode="fast", runner=_fake_runner,
    )
    assert len(fast["report"]["stages"]) == 2
    assert fast["report"]["stages"][0]["stage_name"] == "scale_background"

    instrument = tmp_path / "known.instprm"
    instrument.write_text("GSAS-II instrument parameters\n", encoding="utf-8")
    high = refine_xrd(
        profile, [cif], tmp_path / "high", wavelength_angstrom=1.5406,
        geometry="debye_scherrer", profile_mode="high_accuracy",
        instrument_profile_path=instrument, runner=_fake_runner,
    )
    assert len(high["report"]["stages"]) == 5
    assert high["report"]["stages"][3]["stage_name"] == "sample_size_microstrain"


def test_output_directory_nonempty_is_rejected_before_engine(tmp_path: Path):
    profile, cif = _inputs(tmp_path)
    output = tmp_path / "occupied"
    output.mkdir()
    marker = output / "keep.txt"
    marker.write_text("do not overwrite", encoding="utf-8")
    called = False

    def should_not_run(_request, _folder):
        nonlocal called
        called = True
        raise AssertionError("engine must not run for an occupied output directory")

    with pytest.raises(FileExistsError, match="non-empty"):
        refine_xrd(
            profile, [cif], output, wavelength_angstrom=1.5406,
            geometry="debye_scherrer", runner=should_not_run,
        )
    assert marker.read_text(encoding="utf-8") == "do not overwrite"
    assert called is False


def test_diagnostics_detects_missing_phase_positive_residual_peak(tmp_path: Path):
    residual = [0.0] * 101
    residual[50] = 12.0
    result = xrd_diagnostics.diagnose_refinement(y_diff=residual, instrument_profile_calibrated=True)
    assert any(item["code"] == "positive_residual_peaks" and item["severity"] == "warning" for item in result["findings"])


def test_diagnostics_detects_negative_biso_and_strong_parameter_correlation():
    result = xrd_diagnostics.diagnose_refinement(
        parameters={"Biso": -0.05},
        parameter_correlations={"scale": {"zero_shift": 0.96}},
        instrument_profile_calibrated=True,
    )
    codes = {item["code"] for item in result["findings"]}
    assert "negative_biso" in codes
    assert "strong_parameter_correlation" in codes
    assert result["diagnostic_status"] == "failed"
    assert result["scientific_qc"] == "not_assessed"


def test_qpa_without_internal_standard_declares_crystalline_only(tmp_path: Path):
    _, cif = _inputs(tmp_path)
    qpa = quantitative_phase_analysis(
        [{"phase_name": "phase", "weight_fraction": 1.0,
          "weight_fraction_esd": 0.01, "cif_path": str(cif)}],
        tmp_path / "qpa",
    )
    assert qpa["normalization_basis"] == "crystalline_phases_only"
    assert qpa["amorphous_content_assessed"] is False
    assert NO_STANDARD_WARNING in qpa["warnings"]


def test_diagnostics_blocks_absolute_size_and_microstrain_without_calibration(tmp_path: Path):
    result = xrd_diagnostics.diagnose_refinement(
        instrument_profile_calibrated=False, output_dir=tmp_path / "diagnostics",
    )
    finding = next(item for item in result["findings"] if item["code"] == "instrument_profile_not_calibrated")
    assert finding["severity"] == "warning"
    assert result["absolute_crystallite_size_permitted"] is False
    assert result["absolute_microstrain_permitted"] is False
    assert (tmp_path / "diagnostics" / "refinement_diagnostics.json").is_file()


def test_preferred_orientation_warns_qpa_bias():
    result = xrd_diagnostics.diagnose_refinement(
        march_dollase={"phase-a": 1.24}, instrument_profile_calibrated=True,
    )
    assert any(item["code"] == "preferred_orientation_risk" for item in result["findings"])


def test_qpa_internal_standard_estimates_amorphous_content(tmp_path: Path):
    _, cif = _inputs(tmp_path)
    qpa = quantitative_phase_analysis(
        [
            {"phase_name": "corundum", "weight_fraction": 0.2, "weight_fraction_esd": 0.005, "cif_path": str(cif)},
            {"phase_name": "sample-phase", "weight_fraction": 0.8, "weight_fraction_esd": 0.01, "cif_path": str(cif)},
        ],
        tmp_path / "standard-qpa",
        internal_standard={"phase_name": "corundum", "known_weight_fraction": 0.10},
    )
    assert qpa["normalization_basis"] == "internal_standard_absolute"
    assert qpa["amorphous_content_assessed"] is True
    assert qpa["internal_standard_artifact"]["path"].endswith("phase.cif")
    assert len(qpa["internal_standard_artifact"]["sha256"]) == 64
    assert qpa["amorphous_weight_fraction"] == pytest.approx(0.5)
    assert qpa["internal_standard"]["theoretical_weight_fraction"] == pytest.approx(0.10)
    standard_row = next(row for row in qpa["phases"] if row["phase_name"] == "corundum")
    assert standard_row["absolute_weight_fraction"] == pytest.approx(10.0)
    assert standard_row["absolute_weight_fraction_esd"] is None


def test_gsas_metrics_use_current_scriptable_covariance_contract():
    from data_analysis.xrd_backends.gsas2_adapter import _extract_metrics

    class Histogram:
        residuals = {"wR": 7.5}

    class Project:
        def __getitem__(self, key):
            assert key == "Covariance"
            return {"data": {"Rvals": {
                "Rwp": 7.5, "GOF": 1.5, "Nobs": 1000,
                "Nvars": 10, "RestraintTerms": 0,
            }}}

    metrics = _extract_metrics(Histogram(), Project())
    assert metrics["r_wp"] == pytest.approx(7.5)
    assert metrics["gof"] == pytest.approx(1.5)
    assert metrics["r_exp"] == pytest.approx(5.0)


def test_gsas2_variable_correlation_uses_scriptable_public_signatures():
    from data_analysis.xrd_backends.gsas2_adapter import _correlation_payload

    class Histogram:
        name = "PWDR test"

    class Project:
        def get_VaryList(self):
            return ["scale", "zero"]

        def get_Covariance(self, variable_names):
            assert variable_names == ("scale", "zero")
            return ([1.0, 2.0], [[1.0, 0.96], [0.96, 1.0]])

    names, correlations = _correlation_payload(Project(), Histogram())
    assert names == ["scale", "zero"]
    assert correlations["scale"]["zero"] == pytest.approx(0.96)


def test_qpa_without_standard_warns_even_when_method_blocks_qpa(tmp_path: Path):
    _, cif = _inputs(tmp_path)
    result = quantitative_phase_analysis(
        [{"phase_name": "phase", "weight_fraction": None, "cif_path": str(cif)}],
        tmp_path / "lebail-qpa", method="le_bail",
    )
    assert result["status"] == "BLOCKED"
    assert result["normalization_basis"] == "crystalline_phases_only"
    assert result["amorphous_content_assessed"] is False
    assert NO_STANDARD_WARNING in result["warnings"]


def test_pawley_reflections_are_created_with_extinction_and_powder_multiplicity(monkeypatch):
    import sys
    from types import ModuleType, SimpleNamespace

    from data_analysis.xrd_backends.gsas2_adapter import _prepare_pawley_reflections

    fake_package = ModuleType("GSASII")
    fake_package.GSASIIspc = SimpleNamespace(
        GenHKLf=lambda hkl, _symmetry: (hkl == [0, 0, 1], 4)
    )
    monkeypatch.setitem(sys.modules, "GSASII", fake_package)
    monkeypatch.setitem(sys.modules, "GSASII.GSASIIspc", fake_package.GSASIIspc)

    class Phase:
        data = {"General": {
            "SGData": {"SpGrp": "P 1"}, "Pawley dmin": 1.0, "Pawley dmax": 10.0,
        }, "Pawley ref": []}

        def get_cell(self):
            return [5, 5, 5, 90, 90, 90, 125]

    g2 = SimpleNamespace(GenerateReflections=lambda *_args, **_kwargs: [
        (1, 0, 0, 5.0), (0, 0, 1, 4.0), (1, 1, 0, 1.5),
    ])
    phase = Phase()
    _prepare_pawley_reflections(g2, phase)
    assert phase.data["General"]["doPawley"] is True
    assert phase.data["Pawley ref"] == [
        [1, 0, 0, 8, 5.0, False, 100.0, 1.0],
        [1, 1, 0, 8, 1.5, False, 100.0, 1.0],
    ]


def test_unavailable_child_interpreter_falls_back_to_current_import(monkeypatch, tmp_path: Path):
    from data_analysis.xrd_backends import gsas2_adapter

    profile, cif = _inputs(tmp_path)
    request = {
        "observed_profile_path": str(profile),
        "phases": [str(cif)],
        "wavelength_angstrom": 1.5406,
        "geometry": "debye_scherrer",
        "method": "rietveld",
        "stages": [],
    }
    monkeypatch.setattr(gsas2_adapter, "_resolve_scriptable", lambda _path=None: object())
    called = []

    def fake_direct(_g2, _request, refinement_dir):
        called.append(refinement_dir)
        return {"fallback_used": True}

    monkeypatch.setattr(gsas2_adapter, "_run_with_scriptable", fake_direct)
    result = gsas2_adapter.run_gsas2_refinement(
        request,
        tmp_path / "fallback-output",
        gsas2_python=tmp_path / "missing-python",
    )
    assert result["fallback_used"] is True
    assert len(called) == 1
    assert called[0] == tmp_path / "fallback-output" / "refinement"


def test_gsas_subprocess_script_has_one_hap_branch():
    from data_analysis.xrd_backends.gsas2_adapter import _SUBPROCESS_SCRIPT

    assert _SUBPROCESS_SCRIPT.count('if stage.get("hap"):') == 1


def test_blocked_non_rietveld_qpa_does_not_claim_internal_standard_normalization(
    tmp_path: Path,
):
    _, cif = _inputs(tmp_path)
    result = quantitative_phase_analysis(
        [
            {
                "phase_name": "standard",
                "weight_fraction": 0.2,
                "weight_fraction_esd": 0.01,
                "cif_path": str(cif),
            }
        ],
        tmp_path / "blocked-standard-qpa",
        internal_standard={
            "phase_name": "standard",
            "known_weight_fraction": 0.10,
        },
        method="le_bail",
    )

    assert result["status"] == "BLOCKED"
    assert result["normalization_basis"] == "crystalline_phases_only"
    assert result["amorphous_content_assessed"] is False
    assert result["internal_standard_artifact"] is None


def _run_scriptable_with_instrument_parameters(
    instrument_parameters: dict[str, object],
    tmp_path: Path,
    *,
    cell: object | None = None,
    y_calc: list[float] | None = None,
) -> tuple[dict[str, object], dict[str, object]]:
    from types import SimpleNamespace

    from data_analysis.xrd_backends.gsas2_adapter import _run_with_scriptable

    profile, cif = _inputs(tmp_path)
    refinement_dir = tmp_path / "refinement"
    refinement_dir.mkdir()

    class Histogram:
        name = "PWDR mock"
        residuals = {"wR": 8.2}

        def __init__(self, inst: dict[str, object]):
            self.data = {
                "Instrument Parameters": [inst],
                "Sample Parameters": [{
                    "Shift": [0.0, 0.0, False],
                    "DisplaceX": [0.0, False],
                }],
                "Reflection Lists": {
                    "phase": {
                        "RefList": [
                            [1, 0, 0, 2, 2.5, 10.5],
                            [1, 1, 0, 2, 2.4, 12.5],
                            [2, 0, 0, 2, 2.3, 90.0],
                        ],
                        "Super": False,
                    }
                },
            }

        def setHistEntryValue(self, _entry, _value):
            return None

        def set_refinements(self, parameters):
            assert "Scale" not in parameters.get("Sample Parameters", [])

        def clear_refinements(self, parameters):
            assert parameters == {"Sample Parameters": ["Scale"]}

        def getdata(self, key):
            return {
                "X": [10.0, 11.0, 12.0, 13.0],
                "Yobs": [100.0, 120.0, 90.0, 110.0],
                "Ycalc": y_calc if y_calc is not None else [99.0, 119.0, 91.0, 109.0],
                "Background": [1.0, 1.0, 1.0, 1.0],
                "Residual": [1.0, 1.0, -1.0, 1.0],
            }[key]

        def ComputeMassFracs(self):
            return {"phase": (1.0, 0.0)}

    class Phase:
        def __init__(self):
            self.data = {"General": {"SGData": {"SpGrp": "P 1"}}, "Histograms": {}}

        def get_cell(self):
            return cell if cell is not None else [5.0, 5.0, 5.0, 90.0, 90.0, 90.0, 125.0]

        def set_HAP_refinements(self, _parameters):
            return None

        def set_refinements(self, _parameters):
            return None

        def atoms(self):
            return []

        def export_CIF(self, path):
            Path(path).write_text(
                "data_phase\n_cell_length_a 5.0\n", encoding="utf-8"
            )

    class Project:
        def __init__(self, newgpx):
            self.project_path = Path(newgpx)
            self.histogram = Histogram(instrument_parameters)

        def add_powder_histogram(self, _profile_path, _instrument_profile):
            return self.histogram

        def add_phase(self, *_args, **_kwargs):
            return Phase()

        def do_refinements(self, _steps):
            return None

        def save(self, path=None):
            target = Path(path) if path is not None else self.project_path
            target.write_bytes(b"mock-gsas2-project")

        def get_VaryList(self):
            return []

        def __getitem__(self, key):
            assert key == "Covariance"
            return {"data": {"Rvals": {}}}

    request = {
        "observed_profile_path": str(profile),
        "phases": [{"phase_name": "phase", "cif_path": str(cif)}],
        "wavelength_angstrom": 1.5418,
        "geometry": "Bragg-Brentano",
        "method": "rietveld",
        "initial_shift": -0.2,
        "stages": [{"stage_name": "instrument_contract", "Sample Parameters": ["Scale"]}],
    }
    result = _run_with_scriptable(SimpleNamespace(G2Project=Project), request, refinement_dir)
    assert result["engine"] == "gsas2"
    assert (refinement_dir / "project.gpx").is_file()
    assert (refinement_dir / "calculated_profile.csv").is_file()
    assert (refinement_dir / "bragg_positions.json").is_file()
    assert result["bragg_positions"]["phase"] == [10.5, 12.5]
    return instrument_parameters, result


def test_gsas2_bragg_fallback_applies_zero_and_bragg_brentano_shift(tmp_path: Path):
    from types import SimpleNamespace

    from data_analysis.xrd_backends.gsas2_adapter import _write_bragg_positions

    class Histogram:
        data = {
            "Instrument Parameters": [{"Zero": [0.0, 0.1, False]}],
            "Sample Parameters": [{
                "Gonio. radius": 217.5,
                "Shift": [100.0, 100.0, False],
            }],
        }

    class Engine:
        @staticmethod
        def GenerateReflections(_space_group, _cell, dmin):
            assert dmin > 0
            return [(1, 0, 0, 2.5)]

    phase = SimpleNamespace(
        data={"General": {"SGData": {"SpGrp": "P 1"}}},
        get_cell=lambda: [5, 5, 5, 90, 90, 90],
    )
    target = tmp_path / "bragg_fallback.json"
    positions = _write_bragg_positions(
        Engine(),
        Histogram(),
        [({"phase_name": "phase"}, phase)],
        {"two_theta_deg": [30.0, 40.0]},
        target,
        1.5406,
        "Bragg-Brentano",
    )
    theoretical = 2.0 * math.degrees(math.asin(1.5406 / (2.0 * 2.5)))
    const = 0.09 / (math.pi * 217.5)
    expected = theoretical - const * 4.0 * 100.0 * math.cos(math.radians(theoretical / 2.0)) + 0.1
    assert positions["phase"] == pytest.approx([expected])


def test_gsas2_bragg_export_reads_superspace_reflection_position_column(tmp_path: Path):
    from types import SimpleNamespace

    from data_analysis.xrd_backends.gsas2_adapter import _write_bragg_positions

    class Histogram:
        data = {"Instrument Parameters": [{"Zero": [0.0, 0.0, False]}]}

        def reflections(self):
            return {
                "modulated-phase": {
                    "Super": True,
                    "RefList": [[1, 0, 0, 1, 2, 2.4, 10.75]],
                }
            }

    phase = SimpleNamespace(data={})
    target = tmp_path / "bragg_positions.json"
    positions = _write_bragg_positions(
        SimpleNamespace(),
        Histogram(),
        [({"phase_name": "modulated-phase"}, phase)],
        {"two_theta_deg": [10.0, 11.0]},
        target,
        1.5406,
        "Bragg-Brentano",
    )
    assert positions == {"modulated-phase": [10.75]}
    assert json.loads(target.read_text(encoding="utf-8")) == positions


def test_sample_shift_seed_preserves_legacy_and_current_rows():
    from types import SimpleNamespace

    from data_analysis.xrd_backends.gsas2_adapter import _set_sample_parameter_value

    histogram = SimpleNamespace(data={
        "Sample Parameters": [{
            "Shift": [0.0, 0.0, False],
            "DisplaceX": [0.0, False],
        }]
    })
    _set_sample_parameter_value(histogram, "Shift", -0.31)
    _set_sample_parameter_value(histogram, "DisplaceX", 0.22)
    row = histogram.data["Sample Parameters"][0]
    assert row["Shift"] == [-0.31, -0.31, False]
    assert row["DisplaceX"] == [0.22, False]


@pytest.mark.parametrize(
    ("initial_lam", "expected_lam"),
    [
        ([1.5406, 1.5406, False], [1.5418, 1.5418, False]),
        ([1.5406, False], [1.5418, False]),
    ],
)
def test_gsas2_scriptable_preserves_instrument_parameter_row_shape(
    initial_lam: list[object], expected_lam: list[object], tmp_path: Path
):
    instrument_parameters = {
        "Lam": initial_lam.copy(),
        "Zero": [0.0, 0.0, False],
    }

    instrument_parameters, _ = _run_scriptable_with_instrument_parameters(
        instrument_parameters, tmp_path
    )

    assert instrument_parameters["Lam"] == expected_lam
    if len(expected_lam) == 3:
        # This is the access performed by GSAS-II 5.11.2 PrintInstParms.
        assert instrument_parameters["Lam"][2] is False


def test_gsas2_instrument_parameter_helpers_preserve_flags_and_read_scalar_values():
    from data_analysis.xrd_backends.gsas2_adapter import (
        _get_inst_param_value,
        _set_inst_param_value,
    )

    parameters = {
        "Lam": [1.5406, 1.5406, False],
        "Lam1": [1.5406, 1.5406, False],
        "Lam2": [1.5444, 1.5444, False],
        "Zero": [0.0, 0.125, True],
        "Shift": [0.01, 0.02, False],
        "U": [0.1, 0.2, False],
        "V": [0.3, 0.4, False],
        "W": [0.5, 0.6, False],
        "X": [0.7, 0.8, False],
        "Y": [0.9, 1.0, False],
        "Legacy": [2.0, False],
    }
    assert _get_inst_param_value(parameters, "Lam") == pytest.approx(1.5406)
    assert _get_inst_param_value(parameters, "Zero") == pytest.approx(0.125)
    assert _get_inst_param_value(parameters, "Shift") == pytest.approx(0.02)
    assert _get_inst_param_value(parameters, "Legacy") == pytest.approx(2.0)

    for key in ("Lam", "Lam1", "Lam2", "Zero", "Shift", "U", "V", "W", "X", "Y"):
        previous_flag = parameters[key][2]
        _set_inst_param_value(parameters, key, 3.25)
        assert parameters[key] == [3.25, 3.25, previous_flag]

    _set_inst_param_value(parameters, "Legacy", 3.25)
    assert parameters["Legacy"] == [3.25, False]
    assert _get_inst_param_value(parameters, "Lam") == pytest.approx(3.25)
    assert _get_inst_param_value(parameters, "Zero") == pytest.approx(3.25)
    assert _get_inst_param_value(parameters, "Legacy") == pytest.approx(3.25)

    _set_inst_param_value(parameters, "NewParameter", 4.5)
    assert parameters["NewParameter"] == [4.5, 4.5, False]
    _set_inst_param_value(parameters, "RefinedParameter", 5.5, refine=True)
    assert parameters["RefinedParameter"] == [5.5, 5.5, True]


def test_gsas_subprocess_script_uses_the_same_instrument_parameter_contract():
    from data_analysis.xrd_backends.gsas2_adapter import _SUBPROCESS_SCRIPT

    compile(_SUBPROCESS_SCRIPT, "<GSAS-II subprocess bridge>", "exec")
    assert "def _set_inst_param_value(inst_dict, key, value, refine=None):" in _SUBPROCESS_SCRIPT
    assert '_set_inst_param_value(ip, "Lam", request["wavelength_angstrom"])' in _SUBPROCESS_SCRIPT
    assert '_get_inst_param_value(ip, "Lam")' in _SUBPROCESS_SCRIPT
    assert "def _normalize_cell(raw_cell):" in _SUBPROCESS_SCRIPT
    assert '_normalize_cell(phase.get_cell())' in _SUBPROCESS_SCRIPT
    assert "Polariz." in _SUBPROCESS_SCRIPT
    assert 'hist.clear_refinements({"Sample Parameters": ["Scale"]})' in _SUBPROCESS_SCRIPT
    assert "max(abs(value) for value in profile[\"y_calc\"])" in _SUBPROCESS_SCRIPT
    assert "profile_lengths = {len(values) for values in profile.values()}" in _SUBPROCESS_SCRIPT
    assert "GSAS-II profile contains non-finite values" in _SUBPROCESS_SCRIPT
    assert '_set_sample_parameter_value(hist, sample_key, float(request["initial_shift"]))' in _SUBPROCESS_SCRIPT
    assert 'out / "bragg_positions.json"' in _SUBPROCESS_SCRIPT


def test_gsas2_dict_cells_are_normalized_for_cells_before_and_after(tmp_path: Path):
    from data_analysis.xrd_backends.gsas2_adapter import _normalize_cell

    expected = [4.446, 4.446, 4.446, 90.0, 90.0, 90.0]
    raw_cell = {
        "LENGTH_A": 4.446,
        "length_b": "4.446",
        "c": 4.446,
        "angle_alpha": 90,
        "BETA": 90.0,
        "gamma": 90.0,
        "volume": 87.88,
    }
    assert _normalize_cell(raw_cell) == pytest.approx(expected)
    assert _normalize_cell([*expected, 87.88]) == pytest.approx(expected)

    instrument_parameters: dict[str, object] = {
        "Lam": [1.5406, 1.5406, False],
        "Zero": [0.0, 0.0, False],
    }
    _, result = _run_scriptable_with_instrument_parameters(
        instrument_parameters, tmp_path, cell=raw_cell
    )
    assert result["cells_before"]["phase"] == pytest.approx(expected)
    assert result["cells_after"]["phase"] == pytest.approx(expected)
    assert any("Polariz." in warning for warning in result["warnings"])
    assert any("Polariz." in warning for warning in result["stage_results"][0]["warnings"])

    with pytest.raises(ValueError, match="length_c"):
        _normalize_cell({"a": 4.4, "b": 4.4, "alpha": 90, "beta": 90, "gamma": 90})
    with pytest.raises(ValueError, match="finite"):
        _normalize_cell([4.4, 4.4, float("nan"), 90, 90, 90])


def test_gsas2_all_zero_calculated_profile_fails_closed(tmp_path: Path):
    instrument_parameters: dict[str, object] = {
        "Lam": [1.5406, 1.5406, False],
        "Zero": [0.0, 0.0, False],
    }
    with pytest.raises(RuntimeError, match=r"Polariz.*project\.lst"):
        _run_scriptable_with_instrument_parameters(
            instrument_parameters, tmp_path, y_calc=[0.0, 0.0, 0.0, 0.0]
        )

    profile_path = tmp_path / "refinement" / "calculated_profile.csv"
    assert profile_path.is_file()
    with profile_path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows and all(float(row["y_calc"]) == 0.0 for row in rows)


def test_gsas2_rietveld_scale_and_missing_polariz_are_reported(tmp_path: Path):
    instrument_parameters: dict[str, object] = {
        "Lam": [1.5406, 1.5406, False],
        "Zero": [0.0, 0.0, False],
    }
    _, result = _run_scriptable_with_instrument_parameters(instrument_parameters, tmp_path)
    warnings = result["warnings"]
    assert any("Polariz." in warning for warning in warnings)
    assert any("histogram-level Sample Parameters Scale was removed" in warning for warning in warnings)
