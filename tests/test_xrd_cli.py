from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from data_analysis import xrd, xrd_cli


_NEW_COMMANDS = (
    "cif-fetch",
    "rietx-refine",
    "cross-validate",
    "plot-rietveld",
    "plot-phase-comparison",
    "export-evidence",
    "batch", "series", "series-heatmap", "integrate-2d", "integrate-2d-series",
)


def test_help_lists_wave1_and_wave2_subcommands(capsys):
    try:
        xrd_cli.main(["--help"])
    except SystemExit as exc:
        assert exc.code == 0
    output = capsys.readouterr().out
    for command in (
        "cif-index", "simulate", "phase-search", "phase-review", "refine",
        "qpa", "diagnose", *_NEW_COMMANDS,
    ):
        assert command in output


@pytest.mark.parametrize("command", _NEW_COMMANDS)
def test_new_subcommand_help(command, capsys):
    with pytest.raises(SystemExit) as exc:
        xrd_cli.main([command, "--help"])
    assert exc.value.code == 0
    assert "usage:" in capsys.readouterr().out


def test_simulate_blocked_uses_exit_code_two(monkeypatch, tmp_path: Path, capsys):
    cif = tmp_path / "phase.cif"
    cif.write_text("data_phase\n", encoding="utf-8")
    monkeypatch.setattr(xrd_cli, "simulate_pattern", lambda *_args, **_kwargs: {
        "status": "BLOCKED",
        "reason_code": "tool_unavailable",
        "engine": "pymatgen",
    })

    code = xrd_cli.main([
        "simulate", "--cif", str(cif), "--wavelength-angstrom", "1.5406",
    ])

    assert code == 2
    assert json.loads(capsys.readouterr().out)["status"] == "BLOCKED"


@pytest.mark.parametrize(
    ("command", "runner_name", "arguments"),
    [
        (
            "rietx-refine",
            "run_rietx_refinement",
            ["--request-json", "request.json", "--output-dir", "out"],
        ),
        (
            "plot-rietveld",
            "plot_rietveld_fit",
            ["--profile-csv", "profile.csv", "--output-dir", "out"],
        ),
        (
            "plot-phase-comparison",
            "plot_phase_comparison",
            [
                "--pattern", "pattern.csv",
                "--simulated-patterns-json", "candidates.json",
                "--output-dir", "out",
                "--wavelength-angstrom", "1.5406",
            ],
        ),
    ],
)
def test_new_blocked_subcommands_use_exit_code_two(
    command, runner_name, arguments, monkeypatch, tmp_path: Path, capsys
):
    payload = tmp_path / "request.json"
    payload.write_text("{}", encoding="utf-8")
    profile = tmp_path / "profile.csv"
    profile.write_text("two_theta_deg,y_obs,y_calc,y_bkg,y_diff\n", encoding="utf-8")
    pattern = tmp_path / "pattern.csv"
    pattern.write_text("10,1\n11,2\n12,3\n", encoding="utf-8")
    candidates = tmp_path / "candidates.json"
    candidates.write_text("[]", encoding="utf-8")

    replacements = {
        "request.json": str(payload),
        "profile.csv": str(profile),
        "pattern.csv": str(pattern),
        "candidates.json": str(candidates),
        "out": str(tmp_path / "out"),
    }
    arguments = [replacements.get(value, value) for value in arguments]
    monkeypatch.setattr(xrd_cli, runner_name, lambda *_args, **_kwargs: {
        "status": "BLOCKED",
        "reason_code": "dependency_unavailable",
        "dependency": "optional-tool",
    })

    assert xrd_cli.main([command, *arguments]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "BLOCKED"


def test_simulate_completed_uses_exit_code_zero(monkeypatch, tmp_path: Path):
    cif = tmp_path / "phase.cif"
    cif.write_text("data_phase\n", encoding="utf-8")
    monkeypatch.setattr(xrd_cli, "simulate_pattern", lambda *_args, **_kwargs: {
        "status": "completed", "engine": "pymatgen", "peak_count": 3,
    })

    code = xrd_cli.main([
        "simulate", "--cif", str(cif), "--wavelength-angstrom", "1.5406",
    ])

    assert code == 0


@pytest.mark.parametrize(
    ("zero_flag", "expected_refine_zero"),
    [("--refine-zero", True), ("--lock-zero", False)],
)
def test_refine_cli_forwards_seed_and_ablation_options(
    zero_flag, expected_refine_zero, monkeypatch, tmp_path: Path
):
    captured = {}

    def fake_refine(*args, **kwargs):
        captured.update(kwargs)
        return {"status": "completed", "engine": "gsas2"}

    monkeypatch.setattr(xrd_cli, "refine_xrd", fake_refine)
    code = xrd_cli.main([
        "refine",
        "--input", str(tmp_path / "scan.xy"),
        "--phase", str(tmp_path / "phase.cif"),
        "--output-dir", str(tmp_path / "refined"),
        "--wavelength-angstrom", "1.5406",
        "--geometry", "bragg_brentano",
        "--initial-shift", "-0.32",
        zero_flag,
        "--lock-shift",
        "--lock-cell",
        "--profile-broadening-mode", "single_x",
    ])

    assert code == 0
    assert captured["initial_shift"] == pytest.approx(-0.32)
    assert captured["refine_zero"] is expected_refine_zero
    assert captured["lock_shift"] is True
    assert captured["lock_cell"] is True
    assert captured["profile_broadening_mode"] == "single_x"


def test_plot_phase_comparison_cli_forwards_min_prominence(
    monkeypatch, tmp_path: Path
):
    captured = {}
    simulated = tmp_path / "candidates.json"
    simulated.write_text("[]", encoding="utf-8")

    def fake_plot(*args, **kwargs):
        captured.update(kwargs)
        return {"status": "completed", "figure_id": "xrd.phase.comparison"}

    monkeypatch.setattr(xrd_cli, "plot_phase_comparison", fake_plot)
    code = xrd_cli.main([
        "plot-phase-comparison",
        "--pattern", str(tmp_path / "pattern.csv"),
        "--simulated-patterns-json", str(simulated),
        "--output-dir", str(tmp_path / "plots"),
        "--wavelength-angstrom", "1.5406",
        "--min-prominence", "12.5",
    ])

    assert code == 0
    assert captured["min_prominence"] == pytest.approx(12.5)


def test_legacy_xrd_arguments_are_forwarded(monkeypatch):
    original_argv = sys.argv
    forwarded = []

    def legacy_main():
        forwarded.extend(sys.argv[1:])
        return 0

    monkeypatch.setattr(xrd, "main", legacy_main)
    arguments = ["parse", "--input", "scan.xy", "--output-dir", "derived/xrd"]

    assert xrd_cli.main(arguments) == 0
    assert forwarded == arguments
    assert sys.argv is original_argv


@pytest.mark.parametrize(
    ("command", "runner_name", "arguments"),
    [
        ("series", "analyze_xrd_series", [
            "--frames-json", "frames.json", "--roi-json", "rois.json",
            "--output-dir", "out", "--wavelength-angstrom", "1.5406",
            "--state-variable", "temperature", "--state-unit", "K",
        ]),
        ("series-heatmap", "plot_xrd_series_heatmap", [
            "--series-result-json", "result.json", "--output-dir", "out",
        ]),
        ("integrate-2d", "integrate_2d_frame", [
            "--frame", "frame.edf", "--output-dir", "out",
            "--calibration-json", "calibration.json",
        ]),
        ("integrate-2d-series", "integrate_2d_series", [
            "--frames-json", "frames.json", "--output-dir", "out",
            "--calibration-json", "calibration.json",
        ]),
    ],
)
def test_wave3_blocked_subcommands_use_exit_code_two(
    command, runner_name, arguments, monkeypatch, tmp_path: Path, capsys
):
    frames = tmp_path / "frames.json"
    frames.write_text("[]", encoding="utf-8")
    rois = tmp_path / "rois.json"
    rois.write_text("[]", encoding="utf-8")
    result = tmp_path / "result.json"
    result.write_text('{"report": {}, "_plot_data": []}', encoding="utf-8")
    frame = tmp_path / "frame.edf"
    frame.write_bytes(b"frame")
    calibration = tmp_path / "calibration.json"
    calibration.write_text(
        '{"dist":0.2,"poni1":0.01,"poni2":0.01,"wavelength":1.54e-10,'
        '"detector":"Explicit detector"}',
        encoding="utf-8",
    )
    replacements = {
        "frames.json": str(frames), "rois.json": str(rois),
        "result.json": str(result), "frame.edf": str(frame),
        "calibration.json": str(calibration), "out": str(tmp_path / "out"),
    }
    resolved = [replacements.get(value, value) for value in arguments]
    monkeypatch.setattr(
        xrd_cli, runner_name,
        lambda *_args, **_kwargs: {"status": "BLOCKED", "reason": "optional dependency missing"},
    )
    assert xrd_cli.main([command, *resolved]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "BLOCKED"


def test_batch_without_builtin_workflow_returns_blocked_exit_code_two(
    tmp_path: Path, capsys
):
    samples = tmp_path / "samples.json"
    samples.write_text('{"samples": []}', encoding="utf-8")
    code = xrd_cli.main([
        "batch", "--samples-json", str(samples), "--output-dir", str(tmp_path / "out")
    ])
    assert code == 2
    assert json.loads(capsys.readouterr().out)["status"] == "BLOCKED"


def test_cif_fetch_blocked_uses_exit_code_two(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(xrd_cli, "fetch_cifs_online", lambda *_args, **_kwargs: {
        "status": "BLOCKED",
        "reason_code": "network_unavailable",
        "operation_id": "xrd.cif.fetch",
    })

    code = xrd_cli.main([
        "cif-fetch",
        "--output-dir", str(tmp_path / "cif-cache"),
        "--allowed-elements", "Mn", "O", "H",
    ])

    assert code == 2
    assert json.loads(capsys.readouterr().out)["reason_code"] == "network_unavailable"


def test_json_file_accepts_utf8_bom(tmp_path: Path):
    payload = tmp_path / "bom.json"
    payload.write_bytes(b"\xef\xbb\xbf" + b'{"frames": []}')

    assert xrd_cli._json_file(payload, "test") == {"frames": []}



def test_cif_fetch_accepts_resilience_options_and_partial_exits_zero(
    monkeypatch, tmp_path: Path, capsys
):
    captured = {}

    def partial_fetch(*_args, **kwargs):
        captured.update(kwargs)
        return {"status": "partial", "failed_queries": [{"url": "https://cod.invalid/result"}]}

    monkeypatch.setattr(xrd_cli, "fetch_cifs_online", partial_fetch)
    code = xrd_cli.main([
        "cif-fetch", "--output-dir", str(tmp_path / "partial-cache"),
        "--allowed-elements", "Mn", "O", "--retries", "1",
        "--cod-base-url", "https://cod.example/cod", "--allow-http-fallback",
    ])
    assert code == 0
    assert captured["retries"] == 1
    assert captured["cod_base_url"] == "https://cod.example/cod"
    assert captured["allow_http_fallback"] is True
    assert json.loads(capsys.readouterr().out)["status"] == "partial"
