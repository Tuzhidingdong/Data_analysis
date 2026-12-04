from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from data_analysis.scientific_analysis import _figure_annotation_state, run_scientific_analysis


ROOT = Path(__file__).parents[1]


def _confirm():
    return {
        "status": "confirmed",
        "confirmed_by": "synthetic-test-researcher",
        "confirmed_at": "2026-11-22T12:00:00Z",
        "confirmation_method": "explicit_user_review",
    }


def _write_csv(path: Path, rows: list[dict[str, object]]) -> str:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest


def _role(name: str, role: str, data_type: str) -> dict:
    return {"name": name, "role": role, "data_type": data_type,
            "status": "confirmed", "evidence": "explicit synthetic test design"}


def _write_design(path: Path, *, digest: str, design_type: str,
                  roles: list[dict], **extra) -> dict:
    design = {
        "schema_version": "1.0.0",
        "study_id": "STUDY-SYNTHETIC-001",
        "dataset_id": "DATASET-SYNTHETIC-001",
        "source_artifact_ids": ["ART-SYNTHETIC-001"],
        "source_sha256": digest,
        "design_type": design_type,
        "variable_roles": roles,
        "confirmation": _confirm(),
        **extra,
    }
    path.write_text(json.dumps(design, ensure_ascii=False, indent=2), encoding="utf-8")
    return design


def _write_plan(path: Path, **extra) -> dict:
    plan = {
        "schema_version": "1.0.0",
        "plan_id": "PLAN-SYNTHETIC-001",
        "status": "confirmed",
        "research_question": "How do the declared synthetic conditions relate to the response?",
        "response_variables": ["outcome"],
        "factors": [],
        "covariates": [],
        "block_variables": [],
        "time_variables": [],
        "comparisons": [],
        "models": [],
        "confirmation": _confirm(),
        **extra,
    }
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return plan


def _p1_inputs(tmp_path: Path):
    rows = []
    for sample_index in range(4):
        condition = "A" if sample_index < 2 else "B"
        catalyst = "X" if sample_index % 2 == 0 else "Y"
        for time_h in range(4):
            rows.append({
                "sample": f"S{sample_index + 1}",
                "condition": condition,
                "catalyst": catalyst,
                "dose": float(sample_index + time_h) / 2,
                "time_h": time_h,
                "outcome": 6.0 + (condition == "B") * 1.5 + (catalyst == "Y") * 0.5 + time_h * 0.2,
            })
    source = tmp_path / "normalized.csv"
    digest = _write_csv(source, rows)
    design_path = tmp_path / "study_design.json"
    _write_design(
        design_path, digest=digest, design_type="unknown",
        roles=[
            _role("sample", "sample_id", "identifier"),
            _role("condition", "factor", "categorical"),
            _role("catalyst", "factor", "categorical"),
            _role("dose", "factor", "continuous"),
            _role("time_h", "time", "continuous"),
            _role("outcome", "outcome", "continuous"),
        ],
        sample_id="sample", time_variable="time_h",
    )
    plan_path = tmp_path / "analysis_plan.json"
    _write_plan(
        plan_path,
        factors=["condition", "catalyst", "dose"],
        time_variables=["time_h"],
    )
    return source, design_path, plan_path


def test_versioned_contract_schemas_are_valid_and_accept_confirmed_inputs():
    for name in (
        "study_design.schema.json",
        "analysis_plan.schema.json",
        "analysis_result.schema.json",
        "scientific_statistics_report.schema.json",
    ):
        schema = json.loads((ROOT / "schemas" / name).read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
    # The exact runtime validation of scientific semantics is tested below;
    # JSON Schema is also checked for structural consistency here.


def test_p0_refuses_unconfirmed_variable_roles(tmp_path: Path):
    source, design_path, plan_path = _p1_inputs(tmp_path)
    design = json.loads(design_path.read_text(encoding="utf-8"))
    design["variable_roles"][1]["status"] = "proposed"
    design_path.write_text(json.dumps(design), encoding="utf-8")
    with pytest.raises(ValueError, match="proposed/unconfirmed"):
        run_scientific_analysis(source, design_path, plan_path, tmp_path / "out")


def test_p1_generates_condition_plots_sample_trajectories_and_traceable_evidence(tmp_path: Path):
    source, design_path, plan_path = _p1_inputs(tmp_path)
    output = tmp_path / "analysis"
    design_schema = json.loads((ROOT / "schemas" / "study_design.schema.json").read_text(encoding="utf-8"))
    plan_schema = json.loads((ROOT / "schemas" / "analysis_plan.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(design_schema, format_checker=FormatChecker()).validate(
        json.loads(design_path.read_text(encoding="utf-8"))
    )
    Draft202012Validator(plan_schema, format_checker=FormatChecker()).validate(
        json.loads(plan_path.read_text(encoding="utf-8"))
    )
    result = run_scientific_analysis(source, design_path, plan_path, output)

    assert result["status"] == "COMPLETED_WITH_FIGURE_QC_BLOCK"
    assert result["figure_annotation_status"] == "SKILL_NOT_LOCATED"
    assert result["figure_qc_status"] == "BLOCKED"
    assert result["input_rows"] == 16
    assert result["hypothesis_candidate_count"] > 0
    assert result["hypothesis_synthesis_status"] == "REQUIRES_SCIENTIFIC_REASONING"
    hypothesis_payload = json.loads((output / "hypothesis_discovery.json").read_text(encoding="utf-8"))
    assert hypothesis_payload["analysis_run_id"] == result["analysis_run_id"]
    assert hypothesis_payload["candidate_count"] == result["hypothesis_candidate_count"]
    assert (output / "hypothesis_candidates.csv").is_file()
    assert (output / "condition_profiles.csv").is_file()
    assert (output / "HYPOTHESIS_DISCOVERY_REPORT.md").is_file()
    signal_report = (output / "HYPOTHESIS_DISCOVERY_REPORT.md").read_text(encoding="utf-8")
    assert "not the scientific hypotheses report" in signal_report.lower()
    main_report = (output / "ANALYSIS_REPORT.md").read_text(encoding="utf-8")
    assert "Machine-generated hypothesis signals" in main_report
    assert "scientific synthesis still required" in main_report
    manifest = json.loads((output / "figures" / "plot_manifest.json").read_text(encoding="utf-8"))
    assert manifest["source_artifact_ids"] == ["ART-SYNTHETIC-001"]
    assert manifest["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert manifest["annotation_contract_version"] == "1.0.0"
    manifest_schema = json.loads((ROOT / "schemas" / "figure_annotation_manifest.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(manifest_schema, format_checker=FormatChecker()).validate(manifest)
    assert manifest["plot_font_support"]["status"] in {"CJK_FONT_AVAILABLE", "CJK_FONT_NOT_AVAILABLE"}
    kinds = {item["figure_type"] for item in manifest["figures"] if item.get("status") == "GENERATED"}
    assert {"strip_box", "scatter", "interaction_means", "sample_trajectories"} <= kinds
    for figure in manifest["figures"]:
        if figure.get("status") != "GENERATED":
            continue
        image = output / figure["image_path"]
        data = output / figure["plot_data_path"]
        assert image.is_file() and data.is_file()
        assert hashlib.sha256(image.read_bytes()).hexdigest() == figure["image_sha256"]
        assert hashlib.sha256(data.read_bytes()).hexdigest() == figure["plot_data_sha256"]
        if figure["figure_type"] in {"strip_box", "scatter"}:
            with data.open("r", encoding="utf-8", newline="") as stream:
                assert "facet" not in next(csv.reader(stream))
        assert figure["analysis_run_id"] == result["analysis_run_id"]
    analysis_run = json.loads((output / "analysis_run.json").read_text(encoding="utf-8"))
    assert analysis_run["input_artifact_ids"] == ["ART-SYNTHETIC-001"]
    assert analysis_run["input_dataset_ids"] == ["DATASET-SYNTHETIC-001"]
    assert analysis_run["output_hashes"]["figures/plot_manifest.json"]
    assert all("\\" not in key for key in analysis_run["output_hashes"])
    package = json.loads((output / "evidence_package.json").read_text(encoding="utf-8"))
    assert package["contract_id"] == "scientific-evidence-export"
    assert package["contract_version"] == "1.1.0"
    assert package["statistics_report_count"] == 1
    assert package["statistics_reports"][0]["operation_id"] == "statistics.inference"
    package_schema = json.loads((ROOT / "schemas" / "evidence_package.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(package_schema, format_checker=FormatChecker()).validate(package)
    result_schema = json.loads((ROOT / "schemas" / "analysis_result.schema.json").read_text(encoding="utf-8"))
    inference_schema = json.loads((ROOT / "schemas" / "scientific_statistics_report.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(result_schema, format_checker=FormatChecker()).validate(
        json.loads((output / "analysis_result.json").read_text(encoding="utf-8"))
    )
    Draft202012Validator(inference_schema, format_checker=FormatChecker()).validate(
        json.loads((output / "statistics_inference.json").read_text(encoding="utf-8"))
    )


def _p2_inputs(tmp_path: Path, *, duplicate_unit: bool = False):
    rows = []
    for index in range(32):
        treatment = "treated" if index % 2 else "control"
        dose = float((index * 3) % 9)
        noise = ((index % 5) - 2) * 0.13
        treated = treatment == "treated"
        outcome = 4.0 + (2.0 if treated else 0.0) + 0.3 * dose + (0.2 * dose if treated else 0.0) + noise
        rows.append({
            "unit_id": f"U{index // 2}" if duplicate_unit else f"U{index}",
            "treatment": treatment, "dose": dose, "outcome": outcome,
        })
    source = tmp_path / "inference.csv"
    digest = _write_csv(source, rows)
    design_path = tmp_path / "study_design.json"
    _write_design(
        design_path, digest=digest, design_type="unknown",
        roles=[
            _role("unit_id", "experimental_unit", "identifier"),
            _role("treatment", "factor", "categorical"),
            _role("dose", "covariate", "continuous"),
            _role("outcome", "outcome", "continuous"),
        ],
        experimental_unit="unit_id",
    )
    plan_path = tmp_path / "analysis_plan.json"
    _write_plan(
        plan_path,
        factors=["treatment"], covariates=["dose"],
        comparisons=[{"factor": "treatment", "outcome": "outcome",
                      "control": "control", "treatment": "treated"}],
        models=[{"model_id": "MODEL-1", "outcome": "outcome",
                 "predictors": ["treatment", "dose"],
                 "reference_levels": {"treatment": "control"},
                 "interactions": [["treatment", "dose"]]}],
    )
    return source, design_path, plan_path


def test_p2_welch_effect_and_multifactor_interaction_are_numerically_estimated(tmp_path: Path):
    source, design_path, plan_path = _p2_inputs(tmp_path)
    output = tmp_path / "analysis"
    run_scientific_analysis(source, design_path, plan_path, output)
    inference = json.loads((output / "statistics_inference.json").read_text(encoding="utf-8"))
    assert inference["status"] == "COMPLETED"
    comparison = inference["comparisons"][0]
    assert comparison["status"] == "COMPLETED"
    assert comparison["n_control_independent_units"] == 16
    assert comparison["n_treatment_independent_units"] == 16
    assert comparison["confidence_interval_95"][0] < comparison["mean_difference_treatment_minus_control"] < comparison["confidence_interval_95"][1]
    model = inference["models"][0]
    assert model["status"] == "COMPLETED"
    coefficients = {item["term"]: item["estimate"] for item in model["coefficients"]}
    assert coefficients["treatment[treated]"] == pytest.approx(2.0, abs=0.3)
    assert coefficients["dose"] == pytest.approx(0.3, abs=0.08)
    assert coefficients["treatment[treated]:dose"] == pytest.approx(0.2, abs=0.08)
    assert model["diagnostics"]["matrix_rank"] == model["parameter_count"]
    assert "Holm correction is applied" in " ".join(inference["warnings"])
    assert comparison["standardized_mean_difference_hedges_g"] is not None


def test_p2_refuses_duplicate_rows_per_experimental_unit(tmp_path: Path):
    source, design_path, plan_path = _p2_inputs(tmp_path, duplicate_unit=True)
    result = run_scientific_analysis(source, design_path, plan_path, tmp_path / "analysis")
    inference = json.loads((Path(result["output_dir"]) / "statistics_inference.json").read_text(encoding="utf-8"))
    assert inference["status"] == "NOT_ESTIMABLE"
    assert "repeated observations" in inference["warnings"][0]


def _p3_inputs(tmp_path: Path, *, confirm_assumptions: bool = True):
    rows = []
    for index in range(40):
        treatment = "treated" if index % 2 else "control"
        noise = ((index % 7) - 3) * 0.12
        rows.append({
            "unit_id": f"U{index}",
            "allocation_id": f"A{index}",
            "treatment": treatment,
            "outcome": 10.0 + (3.0 if treatment == "treated" else 0.0) + noise,
        })
    source = tmp_path / "randomized.csv"
    digest = _write_csv(source, rows)
    design_path = tmp_path / "study_design.json"
    _write_design(
        design_path, digest=digest, design_type="randomized_experiment",
        roles=[
            _role("unit_id", "experimental_unit", "identifier"),
            _role("allocation_id", "assignment_unit", "identifier"),
            _role("treatment", "exposure", "categorical"),
            _role("outcome", "outcome", "continuous"),
        ],
        experimental_unit="unit_id", assignment_unit="allocation_id",
        randomization={"status": "confirmed", "assignment_unit": "allocation_id",
                       "method": "synthetic individual random allocation"},
    )
    assumptions = {}
    if confirm_assumptions:
        assumptions = {
            name: {"confirmed": True, "evidence": "explicit synthetic test assumption"}
            for name in ("consistency", "no_interference", "temporal_order")
        }
    plan_path = tmp_path / "analysis_plan.json"
    _write_plan(
        plan_path, factors=["treatment"],
        causal_question={
            "treatment_variable": "treatment", "outcome_variable": "outcome",
            "control_value": "control", "treated_value": "treated",
            "estimand": "ATE", "target_population": "synthetic study population",
            "assumptions": assumptions,
        },
    )
    return source, design_path, plan_path


def test_p3_randomized_design_estimates_known_treatment_effect_only_after_confirmed_assumptions(tmp_path: Path):
    source, design_path, plan_path = _p3_inputs(tmp_path)
    output = tmp_path / "analysis"
    result = run_scientific_analysis(source, design_path, plan_path, output)
    causal = json.loads((output / "causal_report.json").read_text(encoding="utf-8"))
    assert causal["status"] == "CAUSAL_EFFECT_ESTIMATED"
    assert causal["estimand"] == "ATE"
    assert causal["effect"]["mean_difference_treatment_minus_control"] == pytest.approx(3.0, abs=0.1)
    assert causal["effect"]["confidence_interval_95"][0] < 3.0 < causal["effect"]["confidence_interval_95"][1]
    assert result["causal_status"] == "CAUSAL_EFFECT_ESTIMATED"


def test_p3_missing_causal_assumption_downgrades_to_association_only(tmp_path: Path):
    source, design_path, plan_path = _p3_inputs(tmp_path, confirm_assumptions=False)
    output = tmp_path / "analysis"
    run_scientific_analysis(source, design_path, plan_path, output)
    causal = json.loads((output / "causal_report.json").read_text(encoding="utf-8"))
    assert causal["status"] == "ASSOCIATION_ONLY"
    assert not causal.get("effect")
    assert "no_interference" in causal["warnings"][0]


def test_randomized_cluster_assignment_is_not_treated_as_independent_individual_n(tmp_path: Path):
    rows = []
    for cluster in range(8):
        treatment = "treated" if cluster % 2 else "control"
        for individual in range(3):
            rows.append({"cluster": f"C{cluster}", "unit": f"C{cluster}-U{individual}",
                         "treatment": treatment, "outcome": 1 + 2 * (treatment == "treated") + individual * 0.1})
    source = tmp_path / "clustered.csv"
    digest = _write_csv(source, rows)
    design_path = tmp_path / "study_design.json"
    _write_design(
        design_path, digest=digest, design_type="randomized_experiment",
        roles=[
            _role("unit", "experimental_unit", "identifier"),
            _role("cluster", "assignment_unit", "identifier"),
            _role("treatment", "factor", "categorical"),
            _role("outcome", "outcome", "continuous"),
        ],
        experimental_unit="unit", assignment_unit="cluster",
        randomization={"status": "confirmed", "assignment_unit": "cluster", "method": "cluster random allocation"},
    )
    plan_path = tmp_path / "analysis_plan.json"
    _write_plan(plan_path, factors=["treatment"], causal_question={
        "treatment_variable": "treatment", "outcome_variable": "outcome",
        "control_value": "control", "treated_value": "treated",
        "estimand": "ATE", "target_population": "synthetic clusters",
        "assumptions": {
            name: {"confirmed": True, "evidence": "synthetic test"}
            for name in ("consistency", "no_interference", "temporal_order")
        },
    })
    output = tmp_path / "analysis"
    run_scientific_analysis(source, design_path, plan_path, output)
    causal = json.loads((output / "causal_report.json").read_text(encoding="utf-8"))
    assert causal["status"] == "NOT_IDENTIFIABLE"
    assert "cluster-aware" in causal["warnings"][0]


def test_p3_paired_design_estimates_complete_pair_differences(tmp_path: Path):
    rows = []
    for index in range(18):
        base = 7.0 + index * 0.1
        delta = 1.8 + ((index % 5) - 2) * 0.05
        rows.extend([
            {"subject": f"P{index}", "pair": f"P{index}", "treatment": "control", "outcome": base},
            {"subject": f"P{index}", "pair": f"P{index}", "treatment": "treated", "outcome": base + delta},
        ])
    source = tmp_path / "paired.csv"
    digest = _write_csv(source, rows)
    design_path = tmp_path / "study_design.json"
    _write_design(
        design_path, digest=digest, design_type="paired_design",
        roles=[
            _role("subject", "experimental_unit", "identifier"),
            _role("pair", "pairing_id", "identifier"),
            _role("treatment", "factor", "categorical"),
            _role("outcome", "outcome", "continuous"),
        ],
        experimental_unit="subject", pairing_id="pair",
    )
    plan_path = tmp_path / "analysis_plan.json"
    _write_plan(
        plan_path, factors=["treatment"],
        comparisons=[{"factor": "treatment", "outcome": "outcome",
                      "control": "control", "treatment": "treated"}],
        causal_question={
            "treatment_variable": "treatment", "outcome_variable": "outcome",
            "control_value": "control", "treated_value": "treated",
            "estimand": "paired_average_effect", "target_population": "synthetic matched pairs",
            "assumptions": {
                name: {"confirmed": True, "evidence": "explicit synthetic paired design"}
                for name in ("consistency", "no_interference", "temporal_order")
            },
        },
    )
    output = tmp_path / "analysis"
    run_scientific_analysis(source, design_path, plan_path, output)
    causal = json.loads((output / "causal_report.json").read_text(encoding="utf-8"))
    assert causal["status"] == "CAUSAL_EFFECT_ESTIMATED"
    assert causal["effect"]["method"] == "paired_mean_difference"
    assert causal["effect"]["n_complete_pairs"] == 18
    assert causal["effect"]["mean_difference_treated_minus_control"] == pytest.approx(1.8, abs=0.06)
    inference = json.loads((output / "statistics_inference.json").read_text(encoding="utf-8"))
    assert inference["comparisons"][0]["method"] == "paired_t_test"
    assert inference["comparisons"][0]["n_complete_pairs"] == 18


def test_p3_observational_adjustment_estimates_effect_only_with_confirmed_assumptions_and_overlap(tmp_path: Path):
    rows = []
    for index in range(80):
        treatment = "treated" if index % 2 else "control"
        covariate = float((index * 7) % 31)
        noise = ((index % 9) - 4) * 0.025
        outcome = 3.0 + 2.4 * (treatment == "treated") + 0.65 * covariate + noise
        rows.append({
            "unit": f"U{index}", "treatment": treatment,
            "severity": covariate, "outcome": outcome,
        })
    source = tmp_path / "observational.csv"
    digest = _write_csv(source, rows)
    design_path = tmp_path / "study_design.json"
    _write_design(
        design_path, digest=digest, design_type="observational_study",
        roles=[
            _role("unit", "experimental_unit", "identifier"),
            _role("treatment", "exposure", "categorical"),
            _role("severity", "covariate", "continuous"),
            _role("outcome", "outcome", "continuous"),
        ],
        experimental_unit="unit",
    )
    plan_path = tmp_path / "analysis_plan.json"
    _write_plan(
        plan_path, factors=["treatment"], covariates=["severity"],
        causal_question={
            "treatment_variable": "treatment", "outcome_variable": "outcome",
            "control_value": "control", "treated_value": "treated",
            "estimand": "ATE", "target_population": "synthetic observational population",
            "adjustment_covariates": ["severity"],
            "assumptions": {
                name: {"confirmed": True, "evidence": "explicit synthetic assumption"}
                for name in ("consistency", "no_interference", "temporal_order",
                             "no_unmeasured_confounding", "positivity")
            },
        },
    )
    output = tmp_path / "analysis"
    run_scientific_analysis(source, design_path, plan_path, output)
    causal = json.loads((output / "causal_report.json").read_text(encoding="utf-8"))
    assert causal["status"] == "CAUSAL_EFFECT_ESTIMATED"
    assert causal["effect"]["method"] == "covariate_adjusted_linear_standardization"
    assert causal["effect"]["estimate"] == pytest.approx(2.4, abs=0.08)
    assert "untestable" in " ".join(causal["warnings"])


def test_p2_welch_multigroup_and_holm_posthoc_correction(tmp_path: Path):
    rows = []
    for group_index, group in enumerate(("A", "B", "C")):
        for index in range(15):
            noise = ((index % 5) - 2) * 0.12 * (1 + group_index * 0.35)
            rows.append({
                "unit": f"{group}-{index}", "condition": group,
                "outcome": 8.0 + group_index * 1.75 + noise,
            })
    source = tmp_path / "multigroup.csv"
    digest = _write_csv(source, rows)
    design_path = tmp_path / "study_design.json"
    _write_design(
        design_path, digest=digest, design_type="unknown",
        roles=[
            _role("unit", "experimental_unit", "identifier"),
            _role("condition", "factor", "categorical"),
            _role("outcome", "outcome", "continuous"),
        ],
        experimental_unit="unit",
    )
    plan_path = tmp_path / "analysis_plan.json"
    plan = _write_plan(
        plan_path, factors=["condition"],
        group_tests=[{"factor": "condition", "outcome": "outcome",
                      "pairwise": True, "correction": "holm"}],
    )
    plan_schema = json.loads((ROOT / "schemas" / "analysis_plan.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(plan_schema, format_checker=FormatChecker()).validate(plan)
    output = tmp_path / "analysis"
    run_scientific_analysis(source, design_path, plan_path, output)
    inference = json.loads((output / "statistics_inference.json").read_text(encoding="utf-8"))
    assert inference["status"] == "COMPLETED"
    test = inference["group_tests"][0]
    assert test["status"] == "COMPLETED"
    assert test["method"] == "Welch_one_way_ANOVA"
    assert test["group_count"] == 3
    assert len(test["pairwise_comparisons"]) == 3
    for comparison in test["pairwise_comparisons"]:
        assert comparison["p_value_holm_adjusted"] >= comparison["p_value"]
        assert comparison["p_value_holm_adjusted"] <= 1.0
    statistics_schema = json.loads((ROOT / "schemas" / "scientific_statistics_report.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(statistics_schema, format_checker=FormatChecker()).validate(inference)


def test_p3_blocked_randomized_design_uses_confirmed_block_adjusted_ancova(tmp_path: Path):
    rows = []
    for block in ("B1", "B2"):
        for treatment in ("control", "treated"):
            for index in range(12):
                noise = ((index % 5) - 2) * 0.06
                outcome = 9.0 + 2.5 * (treatment == "treated") + 1.7 * (block == "B2") + noise
                rows.append({
                    "unit": f"{block}-{treatment}-{index}",
                    "allocation": f"{block}-{treatment}-{index}",
                    "block": block, "treatment": treatment, "outcome": outcome,
                })
    source = tmp_path / "blocked.csv"
    digest = _write_csv(source, rows)
    design_path = tmp_path / "study_design.json"
    _write_design(
        design_path, digest=digest, design_type="blocked_experiment",
        roles=[
            _role("unit", "experimental_unit", "identifier"),
            _role("allocation", "assignment_unit", "identifier"),
            _role("block", "block", "categorical"),
            _role("treatment", "factor", "categorical"),
            _role("outcome", "outcome", "continuous"),
        ],
        experimental_unit="unit", assignment_unit="allocation",
        randomization={"status": "confirmed", "assignment_unit": "allocation",
                       "method": "synthetic randomized allocation within blocks"},
    )
    plan_path = tmp_path / "analysis_plan.json"
    _write_plan(
        plan_path, factors=["treatment"], block_variables=["block"],
        causal_question={
            "treatment_variable": "treatment", "outcome_variable": "outcome",
            "control_value": "control", "treated_value": "treated",
            "estimand": "block_adjusted_ATE", "target_population": "synthetic blocked population",
            "reference_levels": {"block": "B1"},
            "assumptions": {
                name: {"confirmed": True, "evidence": "explicit synthetic blocked allocation"}
                for name in ("consistency", "no_interference", "temporal_order")
            },
        },
    )
    output = tmp_path / "analysis"
    run_scientific_analysis(source, design_path, plan_path, output)
    causal = json.loads((output / "causal_report.json").read_text(encoding="utf-8"))
    assert causal["status"] == "CAUSAL_EFFECT_ESTIMATED"
    assert causal["effect"]["method"] == "blocked_ANCOVA"
    assert causal["effect"]["estimate"] == pytest.approx(2.5, abs=0.08)
    assert causal["effect"]["adjustment_covariates"] == ["block"]


def test_p2_unbalanced_groups_and_missing_outcomes_report_effective_n(tmp_path: Path):
    rows = []
    for index in range(8):
        rows.append({"unit": f"C{index}", "treatment": "control",
                     "outcome": "" if index == 0 else 5.0 + index * 0.05})
    for index in range(20):
        rows.append({"unit": f"T{index}", "treatment": "treated",
                     "outcome": "" if index in {2, 9} else 7.0 + index * 0.04})
    source = tmp_path / "unbalanced_missing.csv"
    digest = _write_csv(source, rows)
    design_path = tmp_path / "study_design.json"
    _write_design(
        design_path, digest=digest, design_type="unknown",
        roles=[
            _role("unit", "experimental_unit", "identifier"),
            _role("treatment", "factor", "categorical"),
            _role("outcome", "outcome", "continuous"),
        ],
        experimental_unit="unit",
    )
    plan_path = tmp_path / "analysis_plan.json"
    _write_plan(
        plan_path, factors=["treatment"],
        comparisons=[{"factor": "treatment", "outcome": "outcome",
                      "control": "control", "treatment": "treated"}],
    )
    output = tmp_path / "analysis"
    run_scientific_analysis(source, design_path, plan_path, output)
    inference = json.loads((output / "statistics_inference.json").read_text(encoding="utf-8"))
    comparison = inference["comparisons"][0]
    assert comparison["status"] == "COMPLETED"
    assert comparison["n_control_independent_units"] == 7
    assert comparison["n_treatment_independent_units"] == 18
    assert comparison["mean_difference_treatment_minus_control"] > 1.0


def test_p3_observational_treatment_correlated_with_outcome_proxy_but_adjusted_effect_is_zero(tmp_path: Path):
    rows = []
    for severity in range(20):
        for replicate in range(4):
            # Treatment is more common at high severity, while both arms remain
            # represented at every severity value (empirical common support).
            treated = (replicate > 0) if severity >= 10 else (replicate == 0)
            rows.append({
                "unit": f"S{severity}-R{replicate}",
                "treatment": "treated" if treated else "control",
                "severity": float(severity),
                "outcome": 5.0 + 1.4 * severity,
            })
    source = tmp_path / "no_treatment_effect.csv"
    digest = _write_csv(source, rows)
    design_path = tmp_path / "study_design.json"
    _write_design(
        design_path, digest=digest, design_type="observational_study",
        roles=[
            _role("unit", "experimental_unit", "identifier"),
            _role("treatment", "exposure", "categorical"),
            _role("severity", "covariate", "continuous"),
            _role("outcome", "outcome", "continuous"),
        ],
        experimental_unit="unit",
    )
    plan_path = tmp_path / "analysis_plan.json"
    _write_plan(
        plan_path, factors=["treatment"], covariates=["severity"],
        comparisons=[{"factor": "treatment", "outcome": "outcome",
                      "control": "control", "treatment": "treated"}],
        causal_question={
            "treatment_variable": "treatment", "outcome_variable": "outcome",
            "control_value": "control", "treated_value": "treated",
            "estimand": "ATE", "target_population": "synthetic overlap population",
            "adjustment_covariates": ["severity"],
            "assumptions": {
                name: {"confirmed": True, "evidence": "explicit synthetic causal assumption"}
                for name in ("consistency", "no_interference", "temporal_order",
                             "no_unmeasured_confounding", "positivity")
            },
        },
    )
    output = tmp_path / "analysis"
    run_scientific_analysis(source, design_path, plan_path, output)
    causal = json.loads((output / "causal_report.json").read_text(encoding="utf-8"))
    inference = json.loads((output / "statistics_inference.json").read_text(encoding="utf-8"))
    assert inference["comparisons"][0]["mean_difference_treatment_minus_control"] > 3.0
    assert causal["status"] == "CAUSAL_EFFECT_ESTIMATED"
    assert abs(causal["effect"]["estimate"]) < 0.03


def test_p3_observational_no_covariate_overlap_is_not_identifiable(tmp_path: Path):
    rows = []
    for index in range(20):
        rows.append({"unit": f"C{index}", "treatment": "control",
                     "severity": float(index % 5), "outcome": 5.0 + index % 5})
    for index in range(20):
        rows.append({"unit": f"T{index}", "treatment": "treated",
                     "severity": float(10 + index % 5), "outcome": 8.0 + index % 5})
    source = tmp_path / "no_overlap.csv"
    digest = _write_csv(source, rows)
    design_path = tmp_path / "study_design.json"
    _write_design(
        design_path, digest=digest, design_type="observational_study",
        roles=[
            _role("unit", "experimental_unit", "identifier"),
            _role("treatment", "exposure", "categorical"),
            _role("severity", "covariate", "continuous"),
            _role("outcome", "outcome", "continuous"),
        ],
        experimental_unit="unit",
    )
    plan_path = tmp_path / "analysis_plan.json"
    _write_plan(
        plan_path, factors=["treatment"], covariates=["severity"],
        causal_question={
            "treatment_variable": "treatment", "outcome_variable": "outcome",
            "control_value": "control", "treated_value": "treated",
            "estimand": "ATE", "target_population": "synthetic population",
            "adjustment_covariates": ["severity"],
            "assumptions": {
                name: {"confirmed": True, "evidence": "explicit synthetic causal assumption"}
                for name in ("consistency", "no_interference", "temporal_order",
                             "no_unmeasured_confounding", "positivity")
            },
        },
    )
    output = tmp_path / "analysis"
    run_scientific_analysis(source, design_path, plan_path, output)
    causal = json.loads((output / "causal_report.json").read_text(encoding="utf-8"))
    assert causal["status"] == "NOT_IDENTIFIABLE"
    assert "no empirical overlap" in causal["warnings"][0]



def test_figure_annotation_adapter_uses_explicit_manifest_flag_and_requires_per_figure_qc(tmp_path: Path, monkeypatch):
    import subprocess

    skill = tmp_path / "existing-skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text("# Existing Skill", encoding="utf-8")
    manifest = tmp_path / "plot_manifest.json"
    manifest.write_text(json.dumps({
        "figures": [{"figure_id": "FIG-001", "status": "GENERATED"}]
    }), encoding="utf-8")
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        payload["figures"][0]["qc_status"] = "PASS"
        manifest.write_text(json.dumps(payload), encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    monkeypatch.setattr("data_analysis.scientific_analysis.subprocess.run", fake_run)
    state = _figure_annotation_state(str(skill), "wrapper --safe", manifest)
    assert state["status"] == "QC_PASS"
    assert state["per_figure_qc_verified"] is True
    assert captured["argv"][-2] == "--manifest"
    assert Path(captured["argv"][-1]) == manifest.resolve()


def test_figure_annotation_adapter_does_not_accept_partial_qc(tmp_path: Path, monkeypatch):
    import subprocess

    skill = tmp_path / "existing-skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text("# Existing Skill", encoding="utf-8")
    manifest = tmp_path / "plot_manifest.json"
    manifest.write_text(json.dumps({
        "figures": [
            {"figure_id": "FIG-001", "status": "GENERATED"},
            {"figure_id": "FIG-002", "status": "GENERATED"},
        ]
    }), encoding="utf-8")

    def fake_run(argv, **kwargs):
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        payload["figures"][0]["qc_status"] = "PASS"
        manifest.write_text(json.dumps(payload), encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, stdout="partial", stderr="")

    monkeypatch.setattr("data_analysis.scientific_analysis.subprocess.run", fake_run)
    state = _figure_annotation_state(str(skill), "wrapper", manifest)
    assert state["status"] == "INVOKED_QC_UNVERIFIED"
    assert state["per_figure_qc_verified"] is False
