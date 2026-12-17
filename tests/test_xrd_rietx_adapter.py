from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

from data_analysis import xrd_cross_validate
from data_analysis.xrd_backends import rietx_adapter


def _request(tmp_path: Path) -> dict[str, Any]:
    profile = tmp_path / "observed.xy"
    profile.write_text("10 100\n11 120\n12 90\n", encoding="utf-8")
    cif = tmp_path / "phase.cif"
    cif.write_text(
        "data_phase\n"
        "_cell_length_a 5.0\n"
        "_cell_length_b 5.0\n"
        "_cell_length_c 5.0\n"
        "_cell_angle_alpha 90\n"
        "_cell_angle_beta 90\n"
        "_cell_angle_gamma 90\n",
        encoding="utf-8",
    )
    return {
        "observed_profile_path": str(profile),
        "phases": [{"phase_name": "phase-a", "cif_path": str(cif)}],
        "wavelength_angstrom": 1.5406,
        "geometry": "bragg_brentano",
        "goniometer_radius_mm": 217.5,
    }


@pytest.mark.parametrize(
    ("probe_patch", "reason_fragment"),
    [
        ("missing_module", "not importable"),
        ("old_current_python", "Python >= 3.11"),
        ("old_external_python", "Python >= 3.11"),
    ],
)
def test_blocked_runtime_has_no_output_side_effects(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    probe_patch: str,
    reason_fragment: str,
) -> None:
    request = _request(tmp_path)
    output = tmp_path / f"blocked-{probe_patch}"

    if probe_patch == "missing_module":
        completed = __import__("subprocess").CompletedProcess(
            args=[sys.executable, "-c", "import rietx"],
            returncode=0,
            stdout=json.dumps({
                "version": list(sys.version_info[:3]),
                "rietx_available": False,
                "error": "No module named 'rietx'",
            }),
            stderr="",
        )
        monkeypatch.setattr(rietx_adapter.subprocess, "run", lambda *_a, **_k: completed)
        result = rietx_adapter.run_rietx_refinement(request, output)
    elif probe_patch == "old_current_python":
        monkeypatch.setattr(rietx_adapter.sys, "version_info", (3, 10, 13))
        result = rietx_adapter.run_rietx_refinement(request, output)
    else:
        completed = __import__("subprocess").CompletedProcess(
            args=["fake-rietx-python", "-c"],
            returncode=0,
            stdout=json.dumps({"version": [3, 10, 9], "rietx_available": True}),
            stderr="",
        )
        monkeypatch.setattr(rietx_adapter.subprocess, "run", lambda *_a, **_k: completed)
        result = rietx_adapter.run_rietx_refinement(
            request, output, rietx_python="fake-rietx-python"
        )

    assert result["status"] == "BLOCKED"
    assert result["engine"] == "rietx"
    assert result["dependency"] == "rietx"
    assert result["install_extra"] == "xrd-rietx"
    assert reason_fragment in result["reason"]
    assert not output.exists()


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("wavelength_angstrom", "wavelength_angstrom"),
        ("geometry", "geometry"),
    ],
)
def test_explicit_instrument_inputs_are_required_before_any_output(
    tmp_path: Path, field: str, message: str
) -> None:
    request = _request(tmp_path)
    request.pop(field)

    with pytest.raises(ValueError, match=message):
        rietx_adapter.run_rietx_refinement(request, tmp_path / "invalid")

    assert not (tmp_path / "invalid").exists()


def test_bragg_brentano_requires_explicit_goniometer_radius(tmp_path: Path) -> None:
    request = _request(tmp_path)
    request.pop("goniometer_radius_mm")
    output = tmp_path / "missing-radius"

    with pytest.raises(ValueError, match="goniometer_radius_mm"):
        rietx_adapter.run_rietx_refinement(request, output, runner=lambda *_: {})

    assert not output.exists()


def test_current_runtime_isolation_restores_process_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    work_dir = tmp_path / "rietx_work"
    work_dir.mkdir()
    env_keys = (
        "TMPDIR", "TEMP", "TMP", "PYTHONDONTWRITEBYTECODE",
        "NUMBA_CACHE_DIR", "MPLCONFIGDIR", "XDG_CACHE_HOME",
    )
    for key in env_keys:
        monkeypatch.setenv(key, f"before-{key}")
    original_env = {key: os.environ.get(key) for key in env_keys}
    original_cwd = Path.cwd()
    original_tempdir = tempfile.tempdir
    original_bytecode = sys.dont_write_bytecode

    def fake_engine(_request: dict[str, Any], isolated_dir: Path) -> dict[str, bool]:
        assert Path.cwd() == isolated_dir
        assert tempfile.tempdir == str(isolated_dir)
        assert sys.dont_write_bytecode is True
        for key in env_keys:
            assert os.environ[key] != original_env[key]
        return {"isolated": True}

    monkeypatch.setattr(rietx_adapter, "_run_rietx_api", fake_engine)
    assert rietx_adapter._run_direct_isolated({}, work_dir) == {"isolated": True}
    assert Path.cwd() == original_cwd
    assert tempfile.tempdir == original_tempdir
    assert sys.dont_write_bytecode is original_bytecode
    assert {key: os.environ.get(key) for key in env_keys} == original_env


def test_runner_writes_isolated_profile_and_standard_refinement_report(
    tmp_path: Path,
) -> None:
    request = _request(tmp_path)
    output = tmp_path / "rietx-output"
    called: list[Path] = []

    def runner(payload: dict[str, Any], work_dir: Path) -> dict[str, Any]:
        called.append(work_dir)
        assert payload["wavelength_angstrom"] == pytest.approx(1.5406)
        assert payload["geometry"] == "bragg_brentano"
        (work_dir / "engine-intermediate.dat").write_text("private\n", encoding="utf-8")
        return {
            "engine_status": "converged",
            "method": "rietveld",
            "statistics": {"rwp_fraction": 0.052, "gof": 1.15},
            "profile": {
                "two_theta_deg": [10.0, 11.0, 12.0],
                "y_obs": [100.0, 120.0, 90.0],
                "y_calc": [98.0, 119.0, 91.0],
                "y_bkg": [5.0, 5.0, 5.0],
                "y_diff": [2.0, 1.0, -1.0],
            },
            "phases": [
                {
                    "phase_name": "phase-a",
                    "cell": [5.0, 5.0, 5.0, 90.0, 90.0, 90.0],
                    "weight_fraction": 1.0,
                    "weight_percent": 100.0,
                    "space_group": "P 1",
                }
            ],
            "diagnostics": [
                {"severity": "warning", "code": "synthetic_warning", "message": "test"}
            ],
            "refined_structure_cif": "data_refined\n_cell_length_a 5.0\n",
        }

    result = rietx_adapter.run_rietx_refinement(request, output, runner=runner)

    work = output / "rietx_work"
    assert called == [work]
    assert result["status"] == "completed"
    assert result["report_path"] == str(output / "refinement_report.json")
    assert (work / "engine-intermediate.dat").is_file()
    assert (work / "refined_structure.cif").is_file()
    assert not (output / "engine-intermediate.dat").exists()

    with (work / "calculated_profile.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows[0] == ["two_theta_deg", "y_obs", "y_calc", "y_bkg", "y_diff"]
    assert len(rows) == 4

    report = json.loads((output / "refinement_report.json").read_text(encoding="utf-8"))
    assert report["engine"] == "rietx"
    assert report["statistics"]["rwp_percent"] == pytest.approx(5.2)
    assert report["scientific_qc"] == "not_assessed"
    assert report["artifacts"]["calculated_profile_csv"]["path"] == (
        "rietx_work/calculated_profile.csv"
    )
    assert result["report"]["scientific_qc"] == "not_assessed"


def test_nonempty_output_directory_is_rejected_before_runner(
    tmp_path: Path,
) -> None:
    request = _request(tmp_path)
    output = tmp_path / "existing"
    output.mkdir()
    (output / "keep.txt").write_text("existing user data\n", encoding="utf-8")
    called = False

    def runner(_payload: dict[str, Any], _work_dir: Path) -> dict[str, Any]:
        nonlocal called
        called = True
        return {}

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        rietx_adapter.run_rietx_refinement(request, output, runner=runner)

    assert called is False
    assert (output / "keep.txt").read_text(encoding="utf-8") == "existing user data\n"
    assert not (output / "rietx_work").exists()


def _cross_report(
    engine: str,
    *,
    cell_a: float = 5.0,
    weight_percent: float = 60.0,
    rwp_percent: float = 5.0,
    diagnostic_code: str = "instrument_profile_not_calibrated",
) -> dict[str, Any]:
    return {
        "engine": engine,
        "phases": [
            {
                "phase_name": "quartz",
                "cell": [cell_a, 5.0, 5.0, 90.0, 90.0, 90.0],
                "weight_percent": weight_percent,
            }
        ],
        "statistics": {"rwp_percent": rwp_percent, "gof": 1.2},
        "diagnostics": [
            {"severity": "warning", "code": diagnostic_code}
        ],
    }


def test_cross_validation_reports_consistent_without_assessing_scientific_qc(
    tmp_path: Path,
) -> None:
    output = tmp_path / "consistent"
    result = xrd_cross_validate.compare_refinement_runs(
        _cross_report("gsas2"),
        _cross_report("rietx", weight_percent=61.0, rwp_percent=5.5),
        output,
    )

    report = json.loads(
        (output / "cross_validation_report.json").read_text(encoding="utf-8")
    )
    assert result["report"]["agreement_status"] == "consistent"
    assert report["agreement_status"] == "consistent"
    assert report["scientific_qc"] == "not_assessed"
    assert report["diagnostic_comparison"]["overlap"] == [
        "instrument_profile_not_calibrated"
    ]
    assert (output / "cross_validation_summary.csv").is_file()
    assert len(report["inputs_sha256"]["primary"]["refinement_report"]) == 64
    assert len(report["inputs_sha256"]["secondary"]["refinement_report"]) == 64


def test_cross_validation_flags_cell_and_qpa_deviations_over_threshold(
    tmp_path: Path,
) -> None:
    output = tmp_path / "discrepancy"
    result = xrd_cross_validate.compare_refinement_runs(
        _cross_report("gsas2"),
        _cross_report(
            "rietx", cell_a=5.04, weight_percent=65.0, diagnostic_code="rietx_specific_warning"
        ),
        output,
    )

    report = json.loads(
        (output / "cross_validation_report.json").read_text(encoding="utf-8")
    )
    codes = {item["code"] for item in report["discrepancies"]}
    assert result["report"]["agreement_status"] == "discrepancy_review_required"
    assert report["agreement_status"] == "discrepancy_review_required"
    assert "cell_parameter_mismatch" in codes
    assert "qpa_weight_fraction_mismatch" in codes
    assert "diagnostic_code_primary_only" in codes
    assert "diagnostic_code_secondary_only" in codes
    assert report["diagnostic_comparison"]["primary_only"] == [
        "instrument_profile_not_calibrated"
    ]
    assert report["diagnostic_comparison"]["secondary_only"] == [
        "rietx_specific_warning"
    ]
    assert report["scientific_qc"] == "not_assessed"


def test_cross_validation_requires_diagnostics_from_both_engines(
    tmp_path: Path,
) -> None:
    primary = _cross_report("gsas2")
    primary.pop("diagnostics")
    result = xrd_cross_validate.compare_refinement_runs(
        primary,
        _cross_report("rietx"),
        tmp_path / "missing-diagnostics",
    )
    codes = {item["code"] for item in result["report"]["discrepancies"]}
    assert result["report"]["agreement_status"] == "discrepancy_review_required"
    assert "diagnostic_comparison_unavailable" in codes
    assert result["report"]["scientific_qc"] == "not_assessed"


def test_cross_validation_rejects_nonempty_output_directory(tmp_path: Path) -> None:
    output = tmp_path / "already-used"
    output.mkdir()
    (output / "existing.txt").write_text("keep\n", encoding="utf-8")

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        xrd_cross_validate.compare_refinement_runs(
            _cross_report("gsas2"),
            _cross_report("rietx"),
            output,
        )

    assert (output / "existing.txt").read_text(encoding="utf-8") == "keep\n"
