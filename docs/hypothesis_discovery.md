# Hypothesis Discovery

## Purpose

Hypothesis Discovery extends descriptive analysis from reporting what differs to proposing what may be worth testing next. It intentionally accepts local and incomplete evidence. A contrast with one observation on each side can be retained as a candidate signal; a large complete dataset is not a prerequisite for generating a question.

This operation is exploratory. It does not replace study design, statistical inference, causal identification or researcher judgment.

## Input contract and modality independence

The operation consumes normalized observation records, a researcher-confirmed Study Design and Analysis Plan, and modality-specific numerical features or outcomes already produced by validated readers/analysis operations. It is not tied to Excel, CSV or any particular acquisition format. A spectral reader may expose peak position/area features, an image operation may expose calibrated measurements, a simulation reader may expose structural/trajectory observables, and a tabular adapter may expose measured variables. All feed the same role-aware hypothesis interface once units, identity and provenance are explicit.

Only variables declared in the confirmed plan are explored:
- response variables;
- categorical factors and exposures;
- continuous factors and covariates;
- declared time variables (with cross-sectional interpretation kept distinct from within-sample change);
- declared categorical context/block variables for stratification.

No variable meaning is inferred from column names or numeric ranges.

## Candidate families

1. **Categorical contrasts** compare all observed levels of each declared categorical factor/exposure.
2. **Continuous directional patterns** examine declared continuous predictors against outcomes. Exactly two valid observations produce a two-point directional signal, not a correlation coefficient. Three or more observations can produce a descriptive Spearman rank association.
3. **Within-context contrasts** compare factor levels within a declared context level. Any remaining uncontrolled factors are listed.
4. **Condition-bundle contrasts** compare observed combinations of declared categorical factors. They describe the complete bundle and do not isolate the contribution of any single factor.

Local signals are retained even when one group contains one observation. A small group receives a lower evidence grade; it is not silently removed. Candidate volume can be capped with hypothesis_options.max_candidates, and the generated/omitted totals are reported.

## Evidence and interpretation

Every candidate contains:
- stable candidate ID and unreviewed status;
- a plain-language hypothesis statement;
- predictor, response, levels and context;
- observation counts for each side;
- mean/median contrasts, observed ranges and pairwise direction counts where applicable;
- evidence grade;
- exact normalized-table row numbers plus sample ID/name fields when declared;
- unique experimental-unit count when an ID is available, separately from any confirmed independence declaration;
- uncontrolled factors, alternative explanations, supporting follow-up and what could weaken the claim.

A single observation per level can support a provisional statement such as "in the two observed records, level A coincided with a higher outcome than level B". It cannot establish a stable population relationship, statistical significance, reproducibility or causality.

The Analysis Plan may declare response_directions for each response:
- higher_is_better;
- lower_is_better;
- unknown.

Without an explicit preference, the operation only says higher or lower outcome. It does not assume that higher pH, greater capacity, lower impedance, higher model accuracy or any other direction is universally desirable.

## Counterevidence, confounding and conditionality

Main-effect comparisons disclose other recorded categorical factors that were not controlled. Context-stratified candidates are generated where possible so a direction reversal can be noticed instead of hidden in an overall mean. A factor may show different directions in different contexts; this is a potential context-dependent pattern, not automatically an inconsistency.

A bundle contrast should never be rewritten as an isolated single-factor mechanism. Observational patterns may also reflect unrecorded variables, measurement differences, sample history or selection effects.

## Candidate lifecycle

The initial engine emits candidate_unreviewed only. A later researcher/agent review workflow may separately record:
- supported_by_current_observations;
- requires_more_data;
- contradicted_by_observations;
- accepted_for_experimental_validation;
- rejected.

The engine must not promote candidates automatically. Candidate status, evidence grade and inferential result are distinct fields.

## Outputs

The scientific analysis run writes:
- hypothesis_discovery.json: complete machine-readable candidates and source-linked evidence;
- hypothesis_candidates.csv: searchable flattened candidate index;
- HYPOTHESIS_DISCOVERY_REPORT.md: readable candidate list, evidence grades, context, caveats and follow-up directions;
- a hypothesis section in the main scientific analysis report and an Evidence Package pointer.

The Analysis Run hashes the output files. Candidate generation is deterministic for the same input, confirmed design, plan and operation version.

## Non-goals

- No automatic significance testing for each exploratory contrast.
- No automatic causal claims, mechanistic explanations or scientific acceptance.
- No imputation of missing measurements or inference of variable semantics.
- No assumed desirability direction.
- No automatic removal of outliers or low-n groups.
- No writing task-specific samples, measurements or conclusions into the reusable Skill.
