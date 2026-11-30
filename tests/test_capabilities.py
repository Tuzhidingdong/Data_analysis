from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from data_analysis.capabilities import (
    CapabilityUnavailableError,
    get_capability,
    load_capability_registry,
    require_capability,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_capability_registry_matches_its_json_schema():
    registry = load_capability_registry(REPO_ROOT / "registries" / "capabilities.json")
    schema = json.loads((REPO_ROOT / "schemas" / "capabilities.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(registry)


def test_capability_status_legend_covers_all_states_without_claiming_unverified_validation():
    registry = load_capability_registry(REPO_ROOT / "registries" / "capabilities.json")
    expected = {
        "implemented",
        "synthetic_validated",
        "sample_validated",
        "vendor_verified",
        "blocked",
        "unsupported",
    }
    assert set(registry["status_legend"]) == expected
    assert registry["capability_semantics"]["operation_registry"]
    neware = get_capability("reader.neware.ndax", REPO_ROOT / "registries" / "capabilities.json")
    assert neware["status"] == "implemented"
    assert neware["validation"]["real_sample"] == "not_provided"


def test_require_capability_allows_implemented_but_does_not_promote_validation():
    record = require_capability(
        "artifact.local.resolve",
        registry_path=REPO_ROOT / "registries" / "capabilities.json",
    )
    assert record["status"] == "implemented"
    assert record["validation"]["automated_tests"] == "authored_not_verified_on_current_head"


def test_require_capability_fails_closed_for_blocked_and_unsupported():
    with pytest.raises(CapabilityUnavailableError, match="blocked"):
        require_capability(
            "reader.vendor_xrd.sample_acceptance",
            registry_path=REPO_ROOT / "registries" / "capabilities.json",
        )
    with pytest.raises(CapabilityUnavailableError, match="unsupported"):
        require_capability(
            "execution.hpc.scheduler_submission",
            registry_path=REPO_ROOT / "registries" / "capabilities.json",
        )


def test_unknown_capability_and_unknown_allowed_status_are_rejected():
    with pytest.raises(KeyError, match="not registered"):
        get_capability("missing.capability", REPO_ROOT / "registries" / "capabilities.json")
    with pytest.raises(ValueError, match="unknown allowed"):
        require_capability(
            "artifact.local.resolve",
            registry_path=REPO_ROOT / "registries" / "capabilities.json",
            allowed_statuses={"implemented", "ready"},
        )



def test_pipeline_001_request_and_result_examples_validate_against_public_schemas():
    request_schema = json.loads(
        (REPO_ROOT / "schemas" / "data_analysis_request.schema.json").read_text(encoding="utf-8")
    )
    response_schema = json.loads(
        (REPO_ROOT / "schemas" / "data_analysis_response.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(request_schema)
    Draft202012Validator.check_schema(response_schema)

    request = {
        "contract_id": "data-analysis.request",
        "contract_version": "1.0.0",
        "request_id": "REQ-SYNTH-001",
        "project_root": "/tmp/scientific-project",
        "input_artifact_ids": ["ART-SOURCE-001"],
        "capability_ids": ["artifact.local.resolve"],
        "operation_ids": ["eis.parse"],
        "parameters": {"frequency_unit": "Hz"},
        "author_decision_ids": [],
        "output_policy": {
            "derived_artifacts": True,
            "evidence_package": True,
            "evidence_package_path": "/tmp/scientific-project/results/evidence.json"
        },
        "pipeline_context": {
            "pipeline_task_id": "TASK-SYNTH-001",
            "idempotency_key": "IDEM-SYNTH-001",
            "caller": "ProjectPipeline"
        }
    }
    response = {
        "contract_id": "data-analysis.result",
        "contract_version": "1.0.0",
        "request_id": "REQ-SYNTH-001",
        "status": "completed",
        "operation_ids": ["eis.parse"],
        "capability_statuses": [{"capability_id": "artifact.local.resolve", "status": "implemented"}],
        "analysis_run_ids": ["RUN-SYNTH-001"],
        "output_artifact_ids": ["ART-DERIVED-001"],
        "evidence_package": {
            "path": "/tmp/scientific-project/results/evidence.json",
            "sha256": "a" * 64,
            "schema_version": "1.1.0"
        },
        "blocking_reasons": [],
        "warnings": [],
        "state_summaries": {
            "parse_status": {"parsed": 1},
            "quality_status": {"not_assessed": 1},
            "analysis_eligibility": {"not_assessed": 1},
            "use_status": {"undecided": 1}
        },
        "provenance": {
            "input_sha256": {"ART-SOURCE-001": "b" * 64},
            "pipeline_task_id": "TASK-SYNTH-001",
            "idempotency_key": "IDEM-SYNTH-001"
        }
    }
    Draft202012Validator(request_schema).validate(request)
    Draft202012Validator(response_schema).validate(response)
