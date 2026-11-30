from __future__ import annotations

import csv
import json
from pathlib import Path

from jsonschema import Draft202012Validator

from data_analysis.hypothesis_discovery import discover_hypotheses, write_hypothesis_outputs


def _inputs():
    rows = [
        {"sample_id": "S-01", "sample_name": "Alpha", "treatment": "A",
         "environment": "E1", "dose": "1", "outcome": "10"},
        {"sample_id": "S-02", "sample_name": "Beta", "treatment": "B",
         "environment": "E1", "dose": "2", "outcome": "5"},
        {"sample_id": "S-03", "sample_name": "Gamma", "treatment": "A",
         "environment": "E2", "dose": "3", "outcome": "7"},
        {"sample_id": "S-04", "sample_name": "Delta", "treatment": "B",
         "environment": "E2", "dose": "4", "outcome": "9"},
    ]
    roles = {
        "sample_id": {"role": "sample_id", "data_type": "identifier"},
        "sample_name": {"role": "sample_name", "data_type": "identifier"},
        "treatment": {"role": "factor", "data_type": "categorical"},
        "environment": {"role": "factor", "data_type": "categorical"},
        "dose": {"role": "covariate", "data_type": "continuous"},
        "outcome": {"role": "outcome", "data_type": "continuous"},
    }
    design = {
        "dataset_id": "SYNTHETIC-DATASET",
        "source_artifact_ids": ["ART-SYNTHETIC"],
        "sample_id": "sample_id",
        "sample_name": "sample_name",
        "experimental_unit": "sample_id",
        "independence": {"status": "unknown"},
    }
    plan = {
        "response_variables": ["outcome"],
        "factors": ["treatment", "environment"],
        "covariates": ["dose"],
        "time_variables": [],
        "block_variables": [],
        "response_directions": {"outcome": "higher_is_better"},
    }
    return rows, roles, design, plan


def test_one_observation_per_level_is_kept_and_source_linked():
    rows, roles, design, plan = _inputs()
    result = discover_hypotheses(rows[:2], roles, design, {
        **plan, "factors": ["treatment"], "covariates": [],
    })
    item = next(
        candidate for candidate in result["candidates"]
        if candidate["candidate_type"] == "categorical_contrast"
    )
    assert item["evidence_grade"] == "single_observation_signal"
    assert item["n_a_observations"] == item["n_b_observations"] == 1
    assert item["observed_direction"] == "A_HIGHER"
    assert item["potentially_favorable_level"] == "A_POTENTIALLY_FAVORABLE"
    assert item["evidence"]["level_a"]["rows"][0]["sample_id"] == "S-01"
    assert item["evidence"]["level_a"]["rows"][0]["sample_name"] == "Alpha"
    assert item["evidence"]["level_a"]["rows"][0]["source_row_number"] == 2


def test_unknown_response_preference_never_calls_higher_better():
    rows, roles, design, plan = _inputs()
    plan.pop("response_directions")
    result = discover_hypotheses(rows[:2], roles, design, {
        **plan, "factors": ["treatment"], "covariates": [],
    })
    item = next(candidate for candidate in result["candidates"]
                if candidate["candidate_type"] == "categorical_contrast")
    assert item["potentially_favorable_level"] == "NOT_ASSESSED"
    assert item["response_preference"] == "unknown"


def test_two_point_continuous_signal_is_not_misreported_as_correlation():
    rows, roles, design, plan = _inputs()
    result = discover_hypotheses(rows[:2], roles, design, {
        **plan, "factors": [], "covariates": ["dose"], "time_variables": [],
    })
    item = next(candidate for candidate in result["candidates"]
                if candidate["candidate_type"] == "continuous_association")
    assert item["evidence_grade"] == "single_two_point_signal"
    assert item["spearman_rho"] is None
    assert item["two_point_slope"] == -5.0
    assert item["observed_direction"] == "NEGATIVE_TWO_POINT_SIGNAL"


def test_context_stratification_can_expose_direction_reversal():
    rows, roles, design, plan = _inputs()
    result = discover_hypotheses(rows, roles, design, plan)
    contexts = [
        item for item in result["candidates"]
        if item["candidate_type"] == "within_stratum_contrast"
        and item["predictor"] == "treatment"
        and item["context"].get("environment") in {"E1", "E2"}
    ]
    assert len(contexts) == 2
    by_context = {item["context"]["environment"]: item["observed_direction"] for item in contexts}
    assert by_context["E1"] == "A_HIGHER"
    assert by_context["E2"] == "A_LOWER"
    main_effect = next(item for item in result["candidates"]
                       if item["candidate_type"] == "categorical_contrast"
                       and item["predictor"] == "treatment")
    assert main_effect["context_directional_diagnostics"]["direction_reversal_detected"] is True
    assert "context-dependent" in main_effect["hypothesis_scope_warning"]


def test_condition_bundles_are_profiles_not_exhaustive_pairwise_hypotheses():
    rows, roles, design, plan = _inputs()
    result = discover_hypotheses(rows, roles, design, plan)
    assert result["condition_profile_count"] == 4
    assert len(result["condition_profiles"]) == 4
    assert all(item["interpretation_boundary"].endswith("no factor effect is isolated.")
               for item in result["condition_profiles"])
    assert not any(item["candidate_type"] == "condition_bundle_contrast"
                   for item in result["candidates"])
    assert result["condition_profiles"][0]["source_rows"][0]["source_row_number"] >= 2


def test_candidates_have_review_priority_not_probability():
    rows, roles, design, plan = _inputs()
    result = discover_hypotheses(rows, roles, design, plan)
    assert result["candidates"]
    assert all(0 <= item["triage_priority_score"] <= 1 for item in result["candidates"])
    assert all("not a probability" in item["triage_score_interpretation"]
               for item in result["candidates"])
    assert result["candidates"] == sorted(
        result["candidates"], key=lambda item: -item["triage_priority_score"]
    )


def test_candidate_cap_is_applied_and_reported():
    rows, roles, design, plan = _inputs()
    result = discover_hypotheses(rows, roles, design, {**plan, "hypothesis_options": {"max_candidates": 2}})
    assert result["candidate_count"] == 2
    assert result["omitted_candidate_count_due_to_cap"] >= 0


def test_machine_and_human_outputs_are_written(tmp_path: Path):
    rows, roles, design, plan = _inputs()
    result = discover_hypotheses(rows, roles, design, plan)
    paths = write_hypothesis_outputs(result, tmp_path)
    assert (tmp_path / paths["json"]).is_file()
    assert (tmp_path / paths["csv"]).is_file()
    assert (tmp_path / paths["report"]).is_file()
    assert (tmp_path / paths["condition_profiles"]).is_file()
    with (tmp_path / paths["condition_profiles"]).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        profile_rows = list(reader)
        assert "experimental_unit_summary" in (reader.fieldnames or [])
        assert "interpretation_boundary" in (reader.fieldnames or [])
    assert profile_rows
    assert json.loads(profile_rows[0]["experimental_unit_summary"]) == (
        result["condition_profiles"][0]["experimental_unit_summary"]
    )
    assert profile_rows[0]["interpretation_boundary"] == (
        result["condition_profiles"][0]["interpretation_boundary"]
    )
    loaded = json.loads((tmp_path / paths["json"]).read_text(encoding="utf-8"))
    assert loaded["candidate_count"] == result["candidate_count"]
    report = (tmp_path / paths["report"]).read_text(encoding="utf-8")
    assert "not the scientific hypotheses report" in report
    assert "Global limitations" in report



def test_scientific_hypotheses_output_schema_is_valid_and_requires_traceable_reasoning():
    root = Path(__file__).parents[1]
    schema = json.loads((root / "schemas" / "scientific_hypotheses.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    payload = {
        "schema_version": "1.0.0",
        "synthesis_status": "completed_needs_researcher_review",
        "dataset_id": "SYNTHETIC-DATASET",
        "hypotheses": [{
            "hypothesis_id": "HYP-SYNTHETIC-001",
            "status": "candidate_unreviewed",
            "title": "A synthetic testable relation",
            "statement": "The declared predictor may be associated with the response under the stated context.",
            "hypothesis_type": "empirical",
            "scope": "Synthetic fixture only",
            "priority": {"rank": 1, "rationale": "Synthetic test case"},
            "evidence_grade": "single_observation_signal",
            "supporting_evidence": [{
                "description": "One synthetic observation",
                "source_locator": "row:2",
                "sample_id": "SYN-1",
                "sample_name": "Synthetic 1",
                "outcome_values": {"response": 1},
                "conditions": {"factor": "A"}
            }],
            "counterevidence": [],
            "competing_explanations": ["Synthetic measurement noise"],
            "predictions": [{
                "under_hypothesis": "The direction repeats in a matched condition",
                "under_alternative": "The direction does not repeat",
                "discriminating_observation": "One matched follow-up sample"
            }],
            "validation_plan": ["Collect a matched follow-up observation"],
            "support_criteria": ["The direction repeats"],
            "refutation_criteria": ["The direction reverses"]
        }],
        "global_limitations": ["Synthetic fixture"]
    }
    Draft202012Validator(schema).validate(payload)
