from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from data_analysis.xrd_models import (
    InputArtifact, InstrumentContext, ProfileMode, QPAEntry, QPAResult, RefinementConfig,
)
from data_analysis.xrd_backends import build_blocked_result

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_NAMES = (
    "xrd_phase_search.schema.json",
    "xrd_refinement.schema.json",
    "xrd_qpa.schema.json",
    "xrd_diagnostics.schema.json",
)


def artifact() -> dict[str, str]:
    return {"path": "derived/scan.csv", "sha256": "a" * 64}


def examples() -> dict[str, dict]:
    ref = artifact()
    return {
        "xrd_phase_search.schema.json": {
            "schema_version": "1.0.0", "pattern_id": "SCAN-001",
            "search_engine": "fixture", "status": "completed",
            "candidates": [{"phase_id": "phase-1", "formula": "SiO2",
                            "candidate_status": "candidate"}],
            "input_artifacts": [ref], "instrument_profile_calibrated": False,
            "scientific_qc": "not_assessed",
        },
        "xrd_refinement.schema.json": {
            "schema_version": "1.0.0", "pattern_id": "SCAN-001",
            "engine": "fixture", "status": "completed", "profile_mode": "balanced",
            "instrument_profile_calibrated": False,
            "stages": [{"stage": "profile-fit", "status": "completed", "cycle": 5}],
            "input_artifacts": [ref], "scientific_qc": "not_assessed",
        },
        "xrd_qpa.schema.json": {
            "schema_version": "1.0.0", "pattern_id": "SCAN-001",
            "phases": [{"phase_id": "phase-1", "formula": "SiO2", "weight_percent": 100.0}],
            "normalization_basis": "crystalline_phases_only", "amorphous_content_assessed": False,
            "internal_standard_artifact": None,
            "input_artifacts": [ref], "scientific_qc": "not_assessed",
        },
        "xrd_diagnostics.schema.json": {
            "schema_version": "1.0.0", "operation": "xrd.refinement_diagnostics",
            "pattern_id": "SCAN-001", "converged": False,
            "diagnostic_status": "review_required",
            "findings": [{"code": "PROFILE_WARNING", "severity": "warning",
                          "message": "Synthetic diagnostic only"}],
            "finding_count": 1, "input_artifacts": [ref],
            "scientific_qc": "not_assessed", "instrument_profile_calibrated": False,
            "absolute_crystallite_size_permitted": False,
            "absolute_microstrain_permitted": False,
        },
    }


@pytest.mark.parametrize("schema_name", SCHEMA_NAMES)
def test_xrd_schema_is_draft_2020_12_and_sample_validates(schema_name: str) -> None:
    schema = json.loads((ROOT / "schemas" / schema_name).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(examples()[schema_name])


def test_phase_candidate_status_is_required_and_never_assumed_confirmed() -> None:
    schema = json.loads((ROOT / "schemas" / SCHEMA_NAMES[0]).read_text(encoding="utf-8"))
    sample = examples()[SCHEMA_NAMES[0]]
    sample["candidates"][0].pop("candidate_status")
    with pytest.raises(Exception):
        Draft202012Validator(schema).validate(sample)


def test_instrument_context_requires_explicit_positive_finite_wavelength_and_geometry() -> None:
    with pytest.raises(ValueError, match="wavelength_angstrom"):
        InstrumentContext(wavelength_angstrom=0, geometry="reflection")
    with pytest.raises(ValueError, match="wavelength_angstrom"):
        InstrumentContext(wavelength_angstrom=float("nan"), geometry="reflection")
    with pytest.raises(ValueError, match="geometry"):
        InstrumentContext(wavelength_angstrom=1.5406, geometry=" ")
    with pytest.raises(TypeError):
        InstrumentContext(wavelength_angstrom=1.5406)  # type: ignore[call-arg]


def test_instrument_profile_calibration_flag_is_derived_from_existing_file(tmp_path: Path) -> None:
    uncalibrated = InstrumentContext(wavelength_angstrom=1.5406, geometry="reflection")
    assert uncalibrated.instrument_profile_calibrated is False
    profile = tmp_path / "instrument.prm"
    profile.write_text("profile fixture\n", encoding="utf-8")
    calibrated = InstrumentContext(
        wavelength_angstrom=1.5406, geometry="reflection", instrument_profile_path=profile
    )
    assert calibrated.instrument_profile_calibrated is True


def test_high_accuracy_requires_existing_instrument_profile() -> None:
    with pytest.raises(ValueError, match="high_accuracy"):
        RefinementConfig(profile_mode=ProfileMode.HIGH_ACCURACY)
    with pytest.raises(ValueError, match="existing regular file"):
        RefinementConfig(
            profile_mode="high_accuracy", instrument_profile_path="missing-instrument.prm"
        )


def test_blocked_result_has_standard_machine_readable_structure() -> None:
    result = build_blocked_result(
        "GSAS-II", "GSAS-II", "xrd-gsas2", "separate GSAS-II runtime is unavailable"
    )
    assert result == {
        "status": "BLOCKED", "engine": "GSAS-II", "dependency": "GSAS-II",
        "install_extra": "xrd-gsas2",
        "reason": "separate GSAS-II runtime is unavailable",
        "reason_code": "tool_unavailable",
        "dependency_install": "python -m pip install -e '.[xrd-gsas2]'",
    }


def test_qpa_schema_never_assesses_amorphous_without_internal_standard() -> None:
    schema = json.loads((ROOT / "schemas" / "xrd_qpa.schema.json").read_text(encoding="utf-8"))
    sample = examples()["xrd_qpa.schema.json"]
    sample["amorphous_content_assessed"] = True
    with pytest.raises(Exception):
        Draft202012Validator(schema).validate(sample)


def test_qpa_schema_accepts_internal_standard_absolute_mode() -> None:
    schema = json.loads((ROOT / "schemas" / "xrd_qpa.schema.json").read_text(encoding="utf-8"))
    sample = examples()["xrd_qpa.schema.json"]
    sample["normalization_basis"] = "internal_standard_absolute"
    sample["internal_standard_artifact"] = artifact()
    sample["amorphous_content_assessed"] = True
    Draft202012Validator(schema).validate(sample)


def test_qpa_schema_rejects_absolute_mode_without_amorphous_assessment() -> None:
    schema = json.loads((ROOT / "schemas" / "xrd_qpa.schema.json").read_text(encoding="utf-8"))
    sample = examples()["xrd_qpa.schema.json"]
    sample["normalization_basis"] = "internal_standard_absolute"
    sample["internal_standard_artifact"] = artifact()
    with pytest.raises(Exception):
        Draft202012Validator(schema).validate(sample)


def test_all_optional_xrd_backends_return_identical_blocked_keys() -> None:
    from data_analysis.xrd_backends.dara_adapter import _blocked as dara_blocked
    from data_analysis.xrd_backends.gsas2_adapter import blocked_result as gsas2_blocked
    from data_analysis.xrd_backends.pymatgen_sim import _blocked as pymatgen_blocked

    expected = {
        "status",
        "reason_code",
        "engine",
        "dependency",
        "install_extra",
        "dependency_install",
        "reason",
    }
    results = (
        dara_blocked("missing DARA"),
        gsas2_blocked("missing GSAS-II"),
        pymatgen_blocked(),
    )
    assert all(set(result) == expected for result in results)
    assert all(result["status"] == "BLOCKED" for result in results)


def _qpa_result(**overrides) -> QPAResult:
    return QPAResult(
        pattern_id="SCAN-001",
        phases=(QPAEntry(phase_id="phase-1", formula="SiO2", weight_percent=100.0),),
        **overrides,
    )


def test_qpa_result_supports_schema_normalization_bases() -> None:
    crystalline = _qpa_result()
    assert crystalline.normalization_basis == "crystalline_phases_only"
    assert crystalline.amorphous_content_assessed is False

    absolute = _qpa_result(
        normalization_basis="internal_standard_absolute",
        internal_standard_artifact=InputArtifact(path="standard.cif", sha256="a" * 64),
        amorphous_content_assessed=True,
    )
    assert absolute.normalization_basis == "internal_standard_absolute"
    assert absolute.internal_standard_artifact is not None


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"amorphous_content_assessed": True}, "must be false without an internal standard"),
        (
            {"normalization_basis": "internal_standard_absolute"},
            "requires an internal standard artifact",
        ),
        (
            {
                "normalization_basis": "internal_standard_absolute",
                "internal_standard_artifact": InputArtifact(path="standard.cif", sha256="a" * 64),
            },
            "must be true for internal_standard_absolute",
        ),
        (
            {
                "internal_standard_artifact": InputArtifact(path="standard.cif", sha256="a" * 64),
            },
            "cannot include an internal standard",
        ),
        ({"normalization_basis": "unknown"}, "normalization_basis"),
    ],
)
def test_qpa_result_rejects_schema_inconsistent_normalization(
    overrides: dict, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _qpa_result(**overrides)
