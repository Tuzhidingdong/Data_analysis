"""Evidence-grounded, exploratory hypothesis discovery for generic scientific datasets.

The engine consumes researcher-confirmed variable roles and normalized observation
records. It is intentionally reader-agnostic: modality-specific readers should
produce the project's Dataset/Observation or normalized feature table first.
Candidate generation is descriptive and does not perform significance testing or
claim causality.
"""
from __future__ import annotations

import csv
import hashlib
import itertools
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from typing import Any, Mapping, Sequence


DEFAULT_MAX_CANDIDATES = 500
EVIDENCE_ROW_LIMIT = 200


def _number(value: Any) -> float | None:
    token = str(value if value is not None else "").strip()
    if not token:
        return None
    try:
        result = float(token)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def _rank(values: Sequence[float]) -> list[float]:
    """Average ranks for ties (1-based), without a SciPy dependency."""
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    cursor = 0
    while cursor < len(order):
        stop = cursor + 1
        while stop < len(order) and values[order[stop]] == values[order[cursor]]:
            stop += 1
        average_rank = ((cursor + 1) + stop) / 2.0
        for position in range(cursor, stop):
            ranks[order[position]] = average_rank
        cursor = stop
    return ranks


def _correlation(left: Sequence[float], right: Sequence[float]) -> float | None:
    if len(left) != len(right) or len(left) < 3:
        return None
    x_mean, y_mean = _mean(left), _mean(right)
    x_dev = [value - x_mean for value in left]
    y_dev = [value - y_mean for value in right]
    x_norm = math.sqrt(sum(value * value for value in x_dev))
    y_norm = math.sqrt(sum(value * value for value in y_dev))
    if x_norm == 0 or y_norm == 0:
        return None
    return sum(x * y for x, y in zip(x_dev, y_dev)) / (x_norm * y_norm)


def _spearman(left: Sequence[float], right: Sequence[float]) -> float | None:
    if len(left) < 3 or len(left) != len(right):
        return None
    return _correlation(_rank(left), _rank(right))


def _summary(values: Sequence[float]) -> dict[str, Any]:
    ordered = sorted(values)
    n = len(ordered)
    mean_value = _mean(ordered)
    return {
        "n_observations": n,
        "mean": mean_value,
        "median": float(median(ordered)),
        "minimum": ordered[0],
        "maximum": ordered[-1],
        "sample_sd": (
            math.sqrt(sum((value - mean_value) ** 2 for value in ordered) / (n - 1))
            if n > 1 else None
        ),
    }


def _unit_count(indices: Sequence[int], rows: Sequence[Mapping[str, str]],
                design: Mapping[str, Any]) -> dict[str, Any]:
    unit_name = design.get("experimental_unit") or design.get("sample_id")
    if not unit_name:
        return {"unit_variable": None, "unique_unit_count": None,
                "independence_confirmed": False}
    units = {str(rows[index].get(unit_name, "")).strip() for index in indices}
    units.discard("")
    return {
        "unit_variable": unit_name,
        "unique_unit_count": len(units),
        "independence_confirmed": (
            isinstance(design.get("independence"), dict)
            and design["independence"].get("status") == "confirmed"
        ),
    }


def _evidence_rows(
    indices: Sequence[int], values: Sequence[float], rows: Sequence[Mapping[str, str]],
    predictor: str, predictor_value: Any, design: Mapping[str, Any],
) -> dict[str, Any]:
    sample_id_name = design.get("sample_id")
    sample_name_name = design.get("sample_name")
    references = []
    for index, value in zip(indices, values):
        row = rows[index]
        item: dict[str, Any] = {
            "source_row_number": index + 2,
            "predictor_value": predictor_value if predictor_value is not None else row.get(predictor),
            "outcome_value": value,
        }
        if sample_id_name and row.get(sample_id_name, ""):
            item["sample_id"] = row[sample_id_name]
        if sample_name_name and row.get(sample_name_name, ""):
            item["sample_name"] = row[sample_name_name]
        references.append(item)
    return {
        "observation_count": len(indices),
        "rows": references[:EVIDENCE_ROW_LIMIT],
        "truncated": len(references) > EVIDENCE_ROW_LIMIT,
        "experimental_unit_summary": _unit_count(indices, rows, design),
        "source_locator_kind": "normalized_table_data_row_number",
    }


def _candidate_id(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "HYP-" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:12].upper()


def _favorable_direction(direction: str, preference: str) -> str:
    if preference not in {"higher_is_better", "lower_is_better"}:
        return "NOT_ASSESSED"
    higher_is_favorable = preference == "higher_is_better"
    if direction == "A_HIGHER":
        return "A_POTENTIALLY_FAVORABLE" if higher_is_favorable else "B_POTENTIALLY_FAVORABLE"
    if direction == "A_LOWER":
        return "B_POTENTIALLY_FAVORABLE" if higher_is_favorable else "A_POTENTIALLY_FAVORABLE"
    return "NO_CLEAR_PREFERENCE"


def _contrast_candidate(
    *,
    rows: Sequence[Mapping[str, str]],
    design: Mapping[str, Any],
    plan: Mapping[str, Any],
    outcome: str,
    predictor: str,
    level_a: str,
    level_b: str,
    group_a: Sequence[tuple[int, float]],
    group_b: Sequence[tuple[int, float]],
    candidate_type: str,
    context: Mapping[str, str] | None = None,
    uncontrolled_factors: Sequence[str] = (),
) -> dict[str, Any] | None:
    if not group_a or not group_b:
        return None
    indices_a, values_a = [item[0] for item in group_a], [item[1] for item in group_a]
    indices_b, values_b = [item[0] for item in group_b], [item[1] for item in group_b]
    mean_difference = _mean(values_a) - _mean(values_b)
    median_difference = float(median(values_a)) - float(median(values_b))
    wins = ties = losses = 0
    for value_a in values_a:
        for value_b in values_b:
            if value_a > value_b:
                wins += 1
            elif value_a < value_b:
                losses += 1
            else:
                ties += 1
    pair_count = len(values_a) * len(values_b)
    pairwise_support = (wins + 0.5 * ties) / pair_count if pair_count else None
    if pairwise_support > 0.5:
        direction = "A_HIGHER"
    elif pairwise_support < 0.5:
        direction = "A_LOWER"
    elif median_difference > 0 or mean_difference > 0:
        direction = "A_HIGHER"
    elif median_difference < 0 or mean_difference < 0:
        direction = "A_LOWER"
    else:
        return None
    if min(len(values_a), len(values_b)) == 1:
        evidence_grade = "single_observation_signal"
    elif (
        (direction == "A_HIGHER" and pairwise_support >= 0.75)
        or (direction == "A_LOWER" and pairwise_support <= 0.25)
    ):
        evidence_grade = "repeated_directional_pattern"
    else:
        evidence_grade = "mixed_or_overlapping_pattern"
    preference = plan.get("response_directions", {}).get(outcome, "unknown")
    favorable = _favorable_direction(direction, preference)
    context_text = ""
    if context:
        context_text = " within " + ", ".join(f"{key}={value}" for key, value in sorted(context.items()))
    if direction == "A_HIGHER":
        direction_text = f"higher {outcome} values"
    elif direction == "A_LOWER":
        direction_text = f"lower {outcome} values"
    else:
        direction_text = f"no clear directional difference in {outcome}"
    hypothesis = (
        f"Within the observed records{context_text}, {predictor}={level_a!r} "
        f"is associated with {direction_text} than {predictor}={level_b!r}."
    )
    if context and candidate_type == "within_stratum_contrast":
        hypothesis += " This is a context-specific pattern, not a universal factor effect."
    if candidate_type == "condition_bundle_contrast":
        hypothesis += " The compared groups are combined condition bundles; the contribution of individual factors is not isolated."
    locator_a = _evidence_rows(indices_a, values_a, rows, predictor, level_a, design)
    locator_b = _evidence_rows(indices_b, values_b, rows, predictor, level_b, design)
    identity = {
        "dataset_id": design.get("dataset_id"),
        "outcome": outcome, "predictor": predictor, "level_a": level_a,
        "level_b": level_b, "candidate_type": candidate_type, "context": dict(context or {}),
    }
    return {
        "hypothesis_id": _candidate_id(identity),
        "status": "candidate_unreviewed",
        "candidate_type": candidate_type,
        "hypothesis": hypothesis,
        "outcome": outcome,
        "predictor": predictor,
        "level_a": level_a,
        "level_b": level_b,
        "context": dict(context or {}),
        "uncontrolled_factors": list(uncontrolled_factors),
        "observed_direction": direction,
        "potentially_favorable_level": favorable,
        "response_preference": preference,
        "evidence_grade": evidence_grade,
        "n_a_observations": len(values_a),
        "n_b_observations": len(values_b),
        "mean_a": _mean(values_a),
        "mean_b": _mean(values_b),
        "median_a": float(median(values_a)),
        "median_b": float(median(values_b)),
        "mean_difference_a_minus_b": mean_difference,
        "median_difference_a_minus_b": median_difference,
        "pairwise_support_a_higher": pairwise_support,
        "pairwise_counts": {"a_higher": wins, "tie": ties, "a_lower": losses},
        "range_a": [min(values_a), max(values_a)],
        "range_b": [min(values_b), max(values_b)],
        "evidence": {"level_a": locator_a, "level_b": locator_b},
        "alternative_explanations": [
            "Other measured or unmeasured variables may explain the contrast.",
            "Observation counts are not independent experimental-unit counts unless independence is explicitly documented.",
        ],
        "supporting_follow_up": (
            f"Collect additional observations for both levels of {predictor}, "
            "using declared independent experimental units and recording other relevant conditions."
        ),
        "refuting_follow_up": (
            "The candidate would be weakened if a comparable follow-up shows no stable difference "
            "or a consistently reversed direction."
        ),
        "interpretation_boundary": "Exploratory association only; not a significance test or causal effect.",
    }


def _continuous_candidate(
    rows: Sequence[Mapping[str, str]], design: Mapping[str, Any], plan: Mapping[str, Any],
    predictor: str, outcome: str, pairs: Sequence[tuple[int, float, float]],
    role: str,
) -> dict[str, Any] | None:
    if len(pairs) < 2:
        return None
    indices = [item[0] for item in pairs]
    x_values = [item[1] for item in pairs]
    y_values = [item[2] for item in pairs]
    if len(set(x_values)) < 2 or len(set(y_values)) < 2:
        return None
    ordered = sorted(zip(x_values, y_values, indices), key=lambda item: (item[0], item[2]))
    low_x, low_y, low_index = ordered[0]
    high_x, high_y, high_index = ordered[-1]
    slope = (high_y - low_y) / (high_x - low_x) if high_x != low_x else None
    rho = _spearman(x_values, y_values) if len(pairs) >= 3 else None
    if len(pairs) == 2:
        if slope == 0:
            return None
        direction = "POSITIVE_TWO_POINT_SIGNAL" if slope > 0 else "NEGATIVE_TWO_POINT_SIGNAL"
        evidence_grade = "single_two_point_signal"
        wording = (
            f"The two observed points are directionally consistent with a positive relationship between "
            f"{predictor} and {outcome}."
            if direction == "POSITIVE_TWO_POINT_SIGNAL" else
            f"The two observed points are directionally consistent with a negative relationship between "
            f"{predictor} and {outcome}."
            if direction == "NEGATIVE_TWO_POINT_SIGNAL" else
            f"The two observed points do not establish a direction between {predictor} and {outcome}."
        )
    else:
        if rho is None or rho == 0:
            return None
        direction = "POSITIVE_MONOTONIC_PATTERN" if rho > 0 else "NEGATIVE_MONOTONIC_PATTERN"
        evidence_grade = "small_sample_monotonic_pattern" if len(pairs) < 5 else "descriptive_monotonic_pattern"
        wording = (
            f"Higher {predictor} values tend to coincide with higher {outcome} values."
            if direction == "POSITIVE_MONOTONIC_PATTERN" else
            f"Higher {predictor} values tend to coincide with lower {outcome} values."
            if direction == "NEGATIVE_MONOTONIC_PATTERN" else
            f"The observed data do not show a clear monotonic relationship between {predictor} and {outcome}."
        )
    if role == "time":
        wording += " This is cross-sectional across observations, not within-sample temporal change."
    preference = plan.get("response_directions", {}).get(outcome, "unknown")
    potentially_favorable = "NOT_ASSESSED"
    if preference == "higher_is_better" and direction.startswith("POSITIVE"):
        potentially_favorable = "HIGHER_PREDICTOR_POTENTIALLY_FAVORABLE"
    elif preference == "lower_is_better" and direction.startswith("NEGATIVE"):
        potentially_favorable = "HIGHER_PREDICTOR_POTENTIALLY_FAVORABLE"
    elif preference in {"higher_is_better", "lower_is_better"} and direction.startswith(("POSITIVE", "NEGATIVE")):
        potentially_favorable = "LOWER_PREDICTOR_POTENTIALLY_FAVORABLE"
    evidence_rows = []
    sample_id_name, sample_name_name = design.get("sample_id"), design.get("sample_name")
    for index, x_value, y_value in pairs[:EVIDENCE_ROW_LIMIT]:
        item = {"source_row_number": index + 2, "predictor_value": x_value, "outcome_value": y_value}
        if sample_id_name and rows[index].get(sample_id_name, ""):
            item["sample_id"] = rows[index][sample_id_name]
        if sample_name_name and rows[index].get(sample_name_name, ""):
            item["sample_name"] = rows[index][sample_name_name]
        evidence_rows.append(item)
    identity = {
        "dataset_id": design.get("dataset_id"), "predictor": predictor,
        "outcome": outcome, "candidate_type": "continuous_association",
    }
    return {
        "hypothesis_id": _candidate_id(identity),
        "status": "candidate_unreviewed",
        "candidate_type": "continuous_association",
        "hypothesis": wording,
        "outcome": outcome,
        "predictor": predictor,
        "predictor_role": role,
        "observed_direction": direction,
        "potentially_favorable_level": potentially_favorable,
        "response_preference": preference,
        "evidence_grade": evidence_grade,
        "n_observations": len(pairs),
        "spearman_rho": rho,
        "two_point_slope": slope if len(pairs) == 2 else None,
        "low_predictor_endpoint": {"value": low_x, "outcome": low_y, "source_row_number": low_index + 2},
        "high_predictor_endpoint": {"value": high_x, "outcome": high_y, "source_row_number": high_index + 2},
        "evidence": {
            "observation_count": len(pairs), "rows": evidence_rows,
            "truncated": len(pairs) > EVIDENCE_ROW_LIMIT,
            "source_locator_kind": "normalized_table_data_row_number",
            "experimental_unit_summary": _unit_count(indices, rows, design),
        },
        "alternative_explanations": [
            "The observed relationship may be nonlinear or driven by another variable.",
            "Cross-sectional association does not establish temporal order or causality.",
        ],
        "supporting_follow_up": (
            f"Collect observations spanning the relevant {predictor} range with other conditions recorded "
            "and independent experimental units defined."
        ),
        "refuting_follow_up": "The candidate would be weakened if additional observations show no stable monotonic pattern or the reverse direction.",
        "interpretation_boundary": "Exploratory association only; no p-value or causal effect is implied.",
    }


def discover_hypotheses(
    rows: Sequence[Mapping[str, str]],
    roles: Mapping[str, Mapping[str, Any]],
    design: Mapping[str, Any],
    plan: Mapping[str, Any],
) -> dict[str, Any]:
    """Generate traceable candidate hypotheses from generic normalized observations.

    Small groups are intentionally retained. A one-versus-one contrast is recorded
    as a single-observation signal rather than rejected or promoted to inference.
    """
    outcomes = list(plan.get("response_variables", []))
    factor_names = list(dict.fromkeys(
        list(plan.get("factors", [])) + list(plan.get("covariates", [])) +
        list(plan.get("time_variables", []))
    ))
    categorical_names = [
        name for name in factor_names
        if name in roles and roles[name].get("data_type") == "categorical"
    ]
    numeric_names = [
        name for name in factor_names
        if name in roles and roles[name].get("data_type") == "continuous"
    ]
    context_names = list(dict.fromkeys(
        categorical_names + [
            name for name in plan.get("block_variables", [])
            if name in roles and roles[name].get("data_type") == "categorical"
        ]
    ))
    preferences = plan.get("response_directions", {})
    candidates: list[dict[str, Any]] = []
    condition_profiles: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    def add(candidate: dict[str, Any] | None) -> None:
        if candidate is not None:
            candidates.append(candidate)

    for outcome in outcomes:
        for predictor in categorical_names:
            groups: dict[str, list[tuple[int, float]]] = defaultdict(list)
            for index, row in enumerate(rows):
                response = _number(row.get(outcome))
                level = str(row.get(predictor, "")).strip()
                if response is not None and level:
                    groups[level].append((index, response))
            levels = sorted(groups)
            if len(levels) < 2:
                skipped.append({"outcome": outcome, "predictor": predictor,
                                "reason": "fewer_than_two_observed_levels"})
                continue
            for level_a, level_b in itertools.combinations(levels, 2):
                uncontrolled = [name for name in context_names if name != predictor]
                add(_contrast_candidate(
                    rows=rows, design=design, plan=plan, outcome=outcome,
                    predictor=predictor, level_a=level_a, level_b=level_b,
                    group_a=groups[level_a], group_b=groups[level_b],
                    candidate_type="categorical_contrast",
                    uncontrolled_factors=uncontrolled,
                ))
            # Simple contrasts within one declared categorical context. Other
            # factors remain explicitly listed as potentially uncontrolled.
            for context_name in context_names:
                if context_name == predictor:
                    continue
                strata: dict[str, dict[str, list[tuple[int, float]]]] = defaultdict(lambda: defaultdict(list))
                for index, row in enumerate(rows):
                    response = _number(row.get(outcome))
                    level = str(row.get(predictor, "")).strip()
                    context_value = str(row.get(context_name, "")).strip()
                    if response is not None and level and context_value:
                        strata[context_value][level].append((index, response))
                for context_value, level_groups in sorted(strata.items()):
                    available = sorted(level_groups)
                    for level_a, level_b in itertools.combinations(available, 2):
                        remaining = [name for name in context_names if name not in {predictor, context_name}]
                        add(_contrast_candidate(
                            rows=rows, design=design, plan=plan, outcome=outcome,
                            predictor=predictor, level_a=level_a, level_b=level_b,
                            group_a=level_groups[level_a], group_b=level_groups[level_b],
                            candidate_type="within_stratum_contrast",
                            context={context_name: context_value},
                            uncontrolled_factors=remaining,
                        ))

        for predictor in numeric_names:
            pairs = []
            for index, row in enumerate(rows):
                x_value, y_value = _number(row.get(predictor)), _number(row.get(outcome))
                if x_value is not None and y_value is not None:
                    pairs.append((index, x_value, y_value))
            candidate = _continuous_candidate(
                rows, design, plan, predictor, outcome, pairs,
                role=str(roles[predictor].get("role", "other")),
            )
            add(candidate)
            if candidate is None:
                skipped.append({"outcome": outcome, "predictor": predictor,
                                "reason": "fewer_than_two_nonconstant_numeric_pairs"})

        # Preserve each observed condition bundle as a profile. Do not compare
        # every bundle with every other bundle: those contrasts usually change
        # several factors at once and create a large, low-value candidate list.
        # The scientific synthesis stage can select genuinely comparable profiles.
        bundle_factors = [
            name for name in plan.get("factors", [])
            if name in roles and roles[name].get("data_type") == "categorical"
        ]
        if len(bundle_factors) >= 2:
            bundles: dict[str, list[tuple[int, float]]] = defaultdict(list)
            labels: dict[str, dict[str, str]] = {}
            for index, row in enumerate(rows):
                response = _number(row.get(outcome))
                values = {name: str(row.get(name, "")).strip() for name in bundle_factors}
                if response is None or any(not value for value in values.values()):
                    continue
                key = json.dumps(values, ensure_ascii=False, sort_keys=True)
                bundles[key].append((index, response))
                labels[key] = values
            for key in sorted(bundles):
                group = bundles[key]
                values = [item[1] for item in group]
                indices = [item[0] for item in group]
                condition_profiles.append({
                    "profile_id": "CP-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:12].upper(),
                    "outcome": outcome,
                    "conditions": labels[key],
                    **_summary(values),
                    "source_rows": [
                        {
                            "source_row_number": index + 2,
                            "sample_id": rows[index].get(design.get("sample_id", ""), "") or None,
                            "sample_name": rows[index].get(design.get("sample_name", ""), "") or None,
                            "outcome_value": value,
                        }
                        for index, value in group
                    ],
                    "experimental_unit_summary": _unit_count(indices, rows, design),
                    "interpretation_boundary": "Observed condition profile only; no factor effect is isolated.",
                })

    # Surface cross-context direction reversals on the corresponding main-effect
    # candidate instead of allowing an overall average to hide conditional patterns.
    contextual: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in candidates:
        if item["candidate_type"] == "within_stratum_contrast":
            key = (item["outcome"], item["predictor"], item["level_a"], item["level_b"])
            contextual[key].append(item)
    for item in candidates:
        if item["candidate_type"] != "categorical_contrast":
            continue
        key = (item["outcome"], item["predictor"], item["level_a"], item["level_b"])
        matches = contextual.get(key, [])
        main_direction = item["observed_direction"]
        reverse = [
            match for match in matches
            if match["observed_direction"] not in {"NO_CLEAR_DIFFERENCE", main_direction}
        ]
        item["context_directional_diagnostics"] = {
            "within_stratum_contrast_count": len(matches),
            "direction_reversal_detected": bool(reverse),
            "context_directions": [
                {
                    "context": match.get("context", {}),
                    "observed_direction": match.get("observed_direction"),
                    "n_a_observations": match.get("n_a_observations"),
                    "n_b_observations": match.get("n_b_observations"),
                }
                for match in matches
            ],
        }
        if reverse:
            item["hypothesis_scope_warning"] = (
                "The overall direction reverses in at least one recorded context; "
                "treat this as context-dependent and do not state a universal main effect."
            )
            item["alternative_explanations"].append(
                "At least one context-stratified contrast has the opposite direction."
            )
    maximum = plan.get("hypothesis_options", {}).get("max_candidates", DEFAULT_MAX_CANDIDATES)
    if not isinstance(maximum, int) or isinstance(maximum, bool) or maximum < 1:
        raise ValueError("hypothesis_options.max_candidates must be a positive integer")
    # Prioritize signals for scientific review, not as probabilities or
    # inferential confidence. Directional consistency, local sample balance,
    # minimum group size and recorded context control contribute transparently.
    for item in candidates:
        if "n_a_observations" in item:
            support = abs(float(item.get("pairwise_support_a_higher") or 0.5) - 0.5) * 2
            minimum_n = min(item["n_a_observations"], item["n_b_observations"])
            sample_support = minimum_n / (minimum_n + 2)
            balance = minimum_n / max(item["n_a_observations"], item["n_b_observations"])
            context_count = len(item.get("context", {}))
            uncontrolled_count = len(item.get("uncontrolled_factors", []))
            context_control = context_count / max(1, context_count + uncontrolled_count)
            score = 0.40 * support + 0.25 * sample_support + 0.15 * balance + 0.20 * context_control
        else:
            rho = item.get("spearman_rho")
            sample_support = item["n_observations"] / (item["n_observations"] + 2)
            score = (0.65 * abs(rho) + 0.35 * sample_support) if rho is not None else 0.25 * sample_support
        item["triage_priority_score"] = round(float(score), 4)
        item["triage_priority_label"] = (
            "higher_review_priority" if score >= 0.72 else
            "medium_review_priority" if score >= 0.48 else "exploratory_signal"
        )
        item["triage_score_interpretation"] = (
            "Deterministic review ordering only; not a probability, p-value, effect confidence or scientific truth score."
        )
    type_order = {
        "within_stratum_contrast": 0,
        "categorical_contrast": 1,
        "continuous_association": 2,
    }
    candidates.sort(key=lambda item: (
        -item["triage_priority_score"],
        type_order.get(item["candidate_type"], 9),
        item["outcome"], item["predictor"],
        json.dumps(item.get("context", {}), ensure_ascii=False, sort_keys=True),
        str(item.get("level_a", "")), str(item.get("level_b", "")),
    ))
    omitted_count = max(0, len(candidates) - maximum)
    selected = candidates[:maximum]
    type_counts = dict(Counter(item["candidate_type"] for item in selected))
    return {
        "schema_version": "1.0.0",
        "operation_id": "scientific_analysis.hypothesis_discovery",
        "status": "COMPLETED" if selected else "NO_CANDIDATES",
        "scientific_synthesis_status": "REQUIRES_SCIENTIFIC_REASONING",
        "dataset_id": design.get("dataset_id"),
        "source_artifact_ids": list(design.get("source_artifact_ids", [])),
        "source_sha256": design.get("source_sha256"),
        "input_observation_count": len(rows),
        "candidate_count": len(selected),
        "generated_candidate_count_before_cap": len(candidates),
        "omitted_candidate_count_due_to_cap": omitted_count,
        "candidate_type_counts": type_counts,
        "condition_profile_count": len(condition_profiles),
        "condition_profiles": condition_profiles,
        "response_directions": {name: preferences.get(name, "unknown") for name in outcomes},
        "candidates": selected,
        "skipped": skipped,
        "global_limitations": [
            "Candidates are deliberately generated from local patterns, including groups with one observation.",
            "Observation counts are not independent experimental-unit counts.",
            "A candidate is not a validated hypothesis, statistical significance result, or causal effect.",
            "Main-effect contrasts may be confounded; review uncontrolled_factors and context-specific contrasts.",
            "Combined condition comparisons describe the bundle and do not isolate individual factor contributions.",
        ],
    }


def write_hypothesis_outputs(payload: Mapping[str, Any], output_dir: str | Path) -> dict[str, str]:
    """Write machine-readable candidates and a human-readable discovery report."""
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / "hypothesis_discovery.json"
    csv_path = root / "hypothesis_candidates.csv"
    report_path = root / "HYPOTHESIS_DISCOVERY_REPORT.md"
    profile_csv_path = root / "condition_profiles.csv"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                         encoding="utf-8")
    profile_columns = [
        "profile_id", "outcome", "conditions", "n_observations", "mean",
        "median", "minimum", "maximum", "sample_sd", "source_rows",
        "experimental_unit_summary", "interpretation_boundary",
    ]
    with profile_csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=profile_columns)
        writer.writeheader()
        for profile in payload.get("condition_profiles", []):
            writer.writerow({
                **profile,
                "conditions": json.dumps(profile.get("conditions", {}), ensure_ascii=False),
                "source_rows": json.dumps(profile.get("source_rows", []), ensure_ascii=False),
                "experimental_unit_summary": json.dumps(
                    profile.get("experimental_unit_summary", {}), ensure_ascii=False
                ),
                "interpretation_boundary": profile.get("interpretation_boundary", ""),
            })
    columns = [
        "hypothesis_id", "status", "candidate_type", "hypothesis", "outcome", "predictor",
        "level_a", "level_b", "context", "uncontrolled_factors", "observed_direction",
        "potentially_favorable_level", "response_preference", "evidence_grade",
        "n_a_observations", "n_b_observations", "n_observations", "mean_difference_a_minus_b",
        "median_difference_a_minus_b", "pairwise_support_a_higher", "spearman_rho",
        "two_point_slope", "triage_priority_score", "triage_priority_label", "evidence",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for candidate in payload.get("candidates", []):
            writer.writerow({
                **candidate,
                "context": json.dumps(candidate.get("context", {}), ensure_ascii=False),
                "uncontrolled_factors": json.dumps(candidate.get("uncontrolled_factors", []), ensure_ascii=False),
                "evidence": json.dumps(candidate.get("evidence", {}), ensure_ascii=False),
            })
    lines = [
        "# Hypothesis discovery report", "",
        f"- Dataset: {payload.get('dataset_id')}",
        f"- Input observations: {payload.get('input_observation_count')}",
        f"- Raw directional signals: {payload.get('candidate_count')}",
        f"- Condition profiles: {payload.get('condition_profile_count')}",
        f"- Signals omitted by configured cap: {payload.get('omitted_candidate_count_due_to_cap')}",
        "", "## Important: this is not the scientific hypotheses report", "",
        "This file is a deterministic signal index for downstream scientific reasoning. "
        "It deliberately does not claim to be a finished hypothesis synthesis. "
        "The Scientific Data Analysis Skill must inspect the evidence, combine related signals, "
        "generate and challenge distinct scientific explanations, rank useful hypotheses and "
        "write a separate SCIENTIFIC_HYPOTHESES_REPORT.md. Do not deliver this raw inventory alone.",
        "", "## How to read these signals", "",
        "These are evidence-linked, exploratory pattern signals. Small local contrasts are retained, "
        "including one-observation-versus-one-observation comparisons. They are not filtered by "
        "p-value or minimum sample-size thresholds. A small n lowers the evidence grade; it does "
        "not make a pattern irrelevant.", "",
        "A phrase such as 'higher outcome' is descriptive. The engine calls a level potentially "
        "favorable only when the Analysis Plan explicitly declares the response preference. "
        "Otherwise, it does not assume whether a higher or lower response is desirable.", "",
        "Observation counts are not independent replicate counts. Main effects may be confounded; "
        "inspect each candidate's uncontrolled factors and context. Combined condition hypotheses "
        "refer to the full bundle, not an isolated factor.", "",
        "## Directional pattern signals", "",
        "| ID | Type | Signal | Evidence grade | n | Direction | Triage score |",
        "|---|---|---|---|---:|---|---:|",
    ]
    for item in payload.get("candidates", [])[:30]:
        n_label = (
            f"{item.get('n_a_observations')} vs {item.get('n_b_observations')}"
            if "n_a_observations" in item else str(item.get("n_observations"))
        )
        fields = [
            item.get("hypothesis_id"), item.get("candidate_type"), item.get("hypothesis"),
            item.get("evidence_grade"), n_label, item.get("observed_direction"),
            item.get("triage_priority_score"),
        ]
        lines.append("| " + " | ".join(
            "—" if value is None else str(value).replace("|", "\\|").replace("\n", " ")
            for value in fields
        ) + " |")
    if not payload.get("candidates"):
        lines.append("| — | — | No candidate could be generated from the declared variables and available observations. | — | — | — |")
    if len(payload.get("candidates", [])) > 30:
        lines.append(f"Only the 30 highest-triage signals are shown here; all {len(payload.get('candidates', []))} are retained in JSON/CSV for synthesis and audit.")
    lines.extend(["", "## Condition profile index", "",
                  f"All {payload.get('condition_profile_count', 0)} observed condition profiles are preserved in condition_profiles.csv and hypothesis_discovery.json.",
                  "", "## Evidence details for highest-priority signals", ""])
    for item in payload.get("candidates", [])[:20]:
        lines.extend([
            f"### {item.get('hypothesis_id')}", "",
            item.get("hypothesis", ""), "",
            f"- Evidence grade: {item.get('evidence_grade')}. Status: {item.get('status')}.",
            f"- Observed direction: {item.get('observed_direction')}; potentially favorable: {item.get('potentially_favorable_level')}.",
        ])
        if "mean_difference_a_minus_b" in item:
            lines.append(
                f"- Mean difference (A − B): {item.get('mean_difference_a_minus_b')}; "
                f"median difference (A − B): {item.get('median_difference_a_minus_b')}; "
                f"pairwise A-higher support: {item.get('pairwise_support_a_higher')}."
            )
        elif "spearman_rho" in item:
            lines.append(f"- Spearman rho: {item.get('spearman_rho')}; n={item.get('n_observations')}.")
        if item.get("uncontrolled_factors"):
            lines.append(f"- Potentially uncontrolled factors: {', '.join(item['uncontrolled_factors'])}.")
        lines.append(f"- Supporting follow-up: {item.get('supporting_follow_up')}")
        lines.append(f"- What could weaken it: {item.get('refuting_follow_up')}")
        lines.append("- Source-linked observations:")
        evidence = item.get("evidence", {})
        if "level_a" in evidence:
            for group_name in ("level_a", "level_b"):
                group = evidence[group_name]
                lines.append(
                    f"  - {group_name}: " + "; ".join(
                        f"row {row.get('source_row_number')}"
                        + (f", sample {row.get('sample_id')}" if row.get("sample_id") else "")
                        + (f", name {row.get('sample_name')}" if row.get("sample_name") else "")
                        + f", x={row.get('predictor_value')}, y={row.get('outcome_value')}"
                        for row in group.get("rows", [])
                    )
                )
        else:
            lines.append("  - " + "; ".join(
                f"row {row.get('source_row_number')}"
                + (f", sample {row.get('sample_id')}" if row.get("sample_id") else "")
                + f", x={row.get('predictor_value')}, y={row.get('outcome_value')}"
                for row in evidence.get("rows", [])
            ))
        lines.append("")
    lines.extend(["## Global limitations", ""])
    for item in payload.get("global_limitations", []):
        lines.append(f"- {item}")
    lines.extend(["", "Complete structured details and row-level evidence are in "
                  "hypothesis_discovery.json; a flattened index is in "
                  "hypothesis_candidates.csv.", ""])
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return {
        "json": json_path.name,
        "csv": csv_path.name,
        "condition_profiles": profile_csv_path.name,
        "report": report_path.name,
    }
