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
