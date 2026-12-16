from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

from data_analysis.xrd_phase_search import review_phase_search, run_phase_search


def _pattern(path: Path) -> Path:
    path.write_text(
        "two_theta intensity\n"
        "10 1\n11 20\n12 1\n13 2\n14 5\n15 1\n16 1\n17 15\n18 1\n",
        encoding="utf-8",
    )
    return path


def _cifs(directory: Path) -> Path:
    directory.mkdir()
    (directory / "alpha.cif").write_text("data_alpha\n", encoding="utf-8")
    (directory / "beta.cif").write_text("data_beta\n", encoding="utf-8")
    return directory


def _fake_dara(monkeypatch, search_callable):
    module = ModuleType("dara")
    module.__version__ = "mock-1.3.0"
    module.search_phases = search_callable
    monkeypatch.setitem(sys.modules, "dara", module)
    return module


def _fake_bgmn(tmp_path: Path) -> Path:
    executable = tmp_path / "bgmn"
    executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    executable.chmod(executable.stat().st_mode | 0o111)
    return executable


def test_missing_dara_returns_blocked_without_creating_output(monkeypatch, tmp_path: Path):
    monkeypatch.setitem(sys.modules, "dara", None)
    monkeypatch.setattr(
        "data_analysis.xrd_backends.dara_adapter.shutil.which", lambda _: None
    )
    source = _pattern(tmp_path / "sample.xy")
    cifs = _cifs(tmp_path / "cifs")
    output = tmp_path / "derived"

    result = run_phase_search(
        source,
        output,
        cif_database_dir=cifs,
        wavelength_angstrom=1.5406,
        geometry="Bragg-Brentano",
    )

    assert result["status"] == "BLOCKED"
    assert result["reason_code"] == "tool_unavailable"
    assert result["engine"] == "dara"
    assert result["install_extra"] == "xrd-dara"
    assert "DARA Python package" in result["reason"]
    assert not output.exists()


def test_missing_bgmn_returns_blocked_and_names_binary(monkeypatch, tmp_path: Path):
    _fake_dara(monkeypatch, lambda **_: [])
    monkeypatch.setattr(
        "data_analysis.xrd_backends.dara_adapter.shutil.which", lambda _: None
    )
    source = _pattern(tmp_path / "sample.xy")
    cifs = _cifs(tmp_path / "cifs")
    output = tmp_path / "derived"

    result = run_phase_search(
        source,
        output,
        cif_database_dir=cifs,
        wavelength_angstrom=1.5406,
        geometry="Bragg-Brentano",
    )

    assert result["status"] == "BLOCKED"
    assert result["reason_code"] == "tool_unavailable"
    assert "BGMN binary is missing" in result["reason"]
    assert not output.exists()


@pytest.mark.parametrize(
    ("wavelength", "geometry"),
    [(None, "Bragg-Brentano"), (1.5406, None)],
)
def test_required_wavelength_and_geometry_fail_before_engine(
    monkeypatch, tmp_path: Path, wavelength, geometry
):
    _fake_dara(monkeypatch, lambda **_: pytest.fail("engine must not be called"))
    bgmn = _fake_bgmn(tmp_path)
    monkeypatch.setattr(
        "data_analysis.xrd_backends.dara_adapter.shutil.which",
        lambda _: str(bgmn),
    )
    source = _pattern(tmp_path / "sample.xy")
    cifs = _cifs(tmp_path / "cifs")

    with pytest.raises(ValueError):
        run_phase_search(
            source,
            tmp_path / "derived",
            cif_database_dir=cifs,
            wavelength_angstrom=wavelength,
            geometry=geometry,
            bgmn_executable=bgmn,
        )


def test_two_phase_hypotheses_and_unmatched_impurity_are_written(
    monkeypatch, tmp_path: Path
):
    source = _pattern(tmp_path / "sample.xy")
    cifs = _cifs(tmp_path / "cifs")
    bgmn = _fake_bgmn(tmp_path)
    calls = {}

    def fake_search(*, pattern_path, phases, wavelength, instrument_profile, max_phases):
        calls.update({
            "pattern_path": Path(pattern_path),
            "phases": list(phases),
            "wavelength": wavelength,
            "instrument_profile": instrument_profile,
            "max_phases": max_phases,
        })
        assert Path.cwd() == tmp_path / "derived" / "dara_work"
        assert calls["pattern_path"].is_file()
        assert all(Path(item).is_file() for item in phases)
        return [
            {
                "phases": [[str(phases[0])], [str(phases[1])]],
                "rwp_pct": 8.5,
                "matched_peak_count": 2,
                "missing_peaks": [[17.0, 15.0]],
                "foms": [[0.8], [0.7]],
                "lattice_strains": [[0.001], [-0.002]],
            },
            {
                "phases": [[str(phases[0])]],
                "rwp_pct": 12.0,
                "matched_peak_count": 1,
                "missing_peaks": [[17.0, 15.0], [14.0, 5.0]],
                "foms": [[0.5]],
                "lattice_strains": [[0.002]],
            },
        ]

    _fake_dara(monkeypatch, fake_search)
    monkeypatch.setattr(
        "data_analysis.xrd_backends.dara_adapter.shutil.which",
        lambda _: str(bgmn),
    )

    output = tmp_path / "derived"
    result = run_phase_search(
        source,
        output,
        cif_database_dir=cifs,
        wavelength_angstrom=1.5406,
        geometry="Bragg-Brentano",
        max_phases=4,
        bgmn_executable=bgmn,
    )

    assert result["status"] == "completed"
    assert result["candidate_count"] == 2
    assert calls["wavelength"] == pytest.approx(0.15406)
    assert calls["max_phases"] == 4
    assert (output / "candidates.json").is_file()
    assert (output / "candidate_phases.csv").is_file()
    assert (output / "unmatched_peaks.csv").is_file()
    assert (output / "dara_work" / "cifs" / "alpha.cif").is_file()

    payload = json.loads((output / "candidates.json").read_text(encoding="utf-8"))
    assert payload["scientific_qc"] == "not_assessed"
    assert all(item["status"] == "candidate" for item in payload["candidates"])
    assert all(item["phase_count"] >= 1 for item in payload["candidates"])
    assert payload["candidates"][0]["phase_count"] == 2
    assert payload["candidates"][0]["risk_evidence"]["high_intensity_unmatched_peak_count"] == 1
    assert payload["output_sha256"]["candidate_phases.csv"]
    assert payload["output_sha256"]["unmatched_peaks.csv"]

    with (output / "candidate_phases.csv").open(encoding="utf-8", newline="") as stream:
        phase_rows = list(csv.DictReader(stream))
    assert len(phase_rows) >= 3
    assert {row["status"] for row in phase_rows} == {"candidate"}

    with (output / "unmatched_peaks.csv").open(encoding="utf-8", newline="") as stream:
        unmatched_rows = list(csv.DictReader(stream))
    assert len(unmatched_rows) == 1
    assert float(unmatched_rows[0]["two_theta_deg"]) == pytest.approx(17.0)
    assert float(unmatched_rows[0]["d_spacing_angstrom"]) > 0


def test_existing_output_artifact_fails_before_engine_call(monkeypatch, tmp_path: Path):
    bgmn = _fake_bgmn(tmp_path)
    _fake_dara(monkeypatch, lambda **_: pytest.fail("engine must not be called"))
    monkeypatch.setattr(
        "data_analysis.xrd_backends.dara_adapter.shutil.which",
        lambda _: str(bgmn),
    )
    source = _pattern(tmp_path / "sample.xy")
    cifs = _cifs(tmp_path / "cifs")
    output = tmp_path / "derived"
    output.mkdir()
    (output / "candidates.json").write_text("{}", encoding="utf-8")

    with pytest.raises(FileExistsError):
        run_phase_search(
            source,
            output,
            cif_database_dir=cifs,
            wavelength_angstrom=1.5406,
            geometry="Bragg-Brentano",
            bgmn_executable=bgmn,
        )


def test_review_flags_high_intensity_unmatched_experimental_peak(tmp_path: Path):
    candidates = {
        "scientific_qc": "not_assessed",
        "candidates": [
            {
                "candidate_id": "candidate_001",
                "status": "candidate",
                "supporting_evidence": {"rwp_pct": 8.5},
                "risk_evidence": {
                    "unmatched_experimental_peaks": [
                        {
                            "two_theta_deg": 17.0,
                            "intensity": 15.0,
                            "relative_intensity_pct": 75.0,
                            "is_high_intensity": True,
                        }
                    ],
                    "abnormal_peak_widths": [],
                    "abnormal_lattice_strains_fraction": [],
                },
            }
        ],
    }
    path = tmp_path / "candidates.json"
    path.write_text(json.dumps(candidates), encoding="utf-8")

    review = review_phase_search(path)

    assert review["status"] == "review_required"
    assert review["scientific_qc"] == "not_assessed"
    assert review["phase_assignments_confirmed"] is False
    assert any(
        "high-intensity unmatched experimental" in item and "17°" in item
        for item in review["warnings"]
    )
