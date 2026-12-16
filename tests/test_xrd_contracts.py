from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from data_analysis.xrd_models import InstrumentContext, ProfileMode, RefinementConfig
from data_analysis.xrd_backends import build_blocked_result

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "schemas"


def _artifact() -> dict[str, str]:
    return {"path": "derived/scan.csv", "sha256": "a" * 64}


def _schema_examples() -> dict[str, dict]:
    return {
        "xrd_phase_search.schema.json": {
            "schema_version": "1.0.0",
            "pattern_id": "SCAN-001",
            "search_engine": "fixture-search",
            "status": "completed",
            "candidates": [{"phase_id": "phase-1", "formula": "SiO2", "candidate_status": "candidate"}],
            "input_artifacts": [_artifact()],
            "instrument_profile_calibrated": False,
            "scientific_qc": "not_assessed",
        },
        "xrd_refinement.schema.json": {
            "schema_version": "1.0.0",
            "pattern_id": "SCAN-001",
            "engine": "fixture-refiner",
            "status": "completed",
            "profile_mode": "balanced",
            "instrument_profile_calibrated": False,
            "stages": [{"stage": "profile-fit", "status": "completed", "cycle": 5}],
            "input_artifacts": [_artifact()],
            "scientific_qc": "not_assessed",
        },
        "xrd_qpa.schema.json": {
            "schema_version": "1.0.0",
            "pattern_id": "SCAN-001",
            "phases": [{"phase_id": "phase-1", "formula": "SiO2", "weight_percent": 100.0}],
            "crystalline_only_basis": True,
            "amorphous_content_assessed": False,
            "input_artifacts": [_artifact()],
            "scientific_qc": "not_assessed",
        },
        "xrd_diagnostics.schema.json": {
            "schema_version": "1.0.0",
            "pattern_id": "SCAN-001",
            "findings": [{"code": "PROFILE_WARNING", "severity": "warning", "message": "Synthetic diagnostic only"}],
            "input_artifacts": [_artifact()],
            "scientific_qc": "not_assessed",
        },
    }


@pytest.mark.parametrize("schema_name,example", list(_schema_examples().items()))
def test_xrd_schemas_and_minimal_examples_validate(schema_name: str, example: dict) -> None:
    schema = json.loads((SCHEMAS / schema_name).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(example)


def test_phase_search_schema_does_not_default_or_assume_confirmed_candidate() -> None:
    sc