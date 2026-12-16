from __future__ import annotations

import json
from pathlib import Path

from data_analysis import xrd_cli


def test_help_lists_wave1_subcommands(capsys):
    try:
        xrd_cli.main(["--help"])
    except SystemExit as exc:
        assert exc.code == 0
    output = capsys.readouterr().out
    for command in ("cif-index", "simulate", "phase-search", "phase-review", "refine", "qpa", "diagnose"):
        assert command in output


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
