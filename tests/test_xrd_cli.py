from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from data_analysis import xrd, xrd_cli


_NEW_COMMANDS = (
    "rietx-refine",
    "cross-validate",
    "plot-rietveld",
    "plot-phase-comparison",
    "export-evidence",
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
