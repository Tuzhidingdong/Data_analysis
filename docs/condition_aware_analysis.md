# Condition-aware scientific analysis

## Scope and execution boundary

The generic engine consumes a normalized delimited table. It does not depend on Excel, XRD, XANES, EIS or any other specific Reader. Existing specialist modules remain separate and continue to perform modality-specific calculations. A specialist Reader or upstream conversion only has to provide a normalized table, registered source Artifact IDs and a Dataset ID.

Install and run:

\`\`\`bash
python -m pip install -e ".[science-analysis]"
da-science analyze --input PROJECT/data/derived/normalized.csv --study-design PROJECT/metadata/study_design.json --analysis-plan PROJECT/metadata/analysis_plan.json --output-dir PROJECT/results/analysis
\`\`\`

The input table is read-only. The output directory must not exist before the run and must be outside raw or original_received. The engine hashes the input before and after reading and again before promoting staged outputs. A source mutation aborts the run.

## Study Design contract

Use schemas/study_design.schema.json. The execution layer requires:

- study_id, dataset_id and actual registered source_artifact_ids;
- a design type (randomized_experiment, blocked_experiment, paired_design, repeated_measures, observational_study, computational_study or unknown);
- one confirmed variable_roles entry for each variable used by the Analysis Plan;
- a confirmation record with status confirmed, confirmed_by, ISO-8601 confirmed_at and confirmation_method explicit_user_review.

Every role entry has name, role, data_type and status confirmed. The allowed roles include outcome, factor/exposure, covariate, block, time/axis, sample ID, experimental unit, assignment unit, replicate ID, pairing ID and cluster ID. A model can only use confirmed roles. The engine never promotes proposed roles automatically.

experimental_unit is distinct from observation_count. The initial independent-sample estimators require a unique experimental-unit ID per analyzed row. Repeated rows per unit, clustered observations, or assignment to clusters containing multiple experimental units are not treated as independent observations; inference is refused until a matching estimator exists. Missing or unknown independent-unit declarations do not become an inferred n.

## Analysis Plan contract

Use schemas/analysis_plan.schema.json. It must contain:

- a confirmed research question;
- response_variables, factors, covariates, block_variables and time_variables;
- explicit comparison specifications (factor, outcome, control, treatment);
- explicit model specifications (model_id, outcome, predictors), categorical reference_levels and pre-specified pairwise interactions;
- an optional causal_question with treatment/control, outcome, estimand, target population, adjustment covariates and evidence-backed assumption confirmations.

The current plotting and initial numeric inference engine expects continuous outcomes. Factors must be declared categorical or continuous. No column is assigned a scientific role based on its name, range, date format, row order or correlation.

## Initial capabilities and limitations

### Exploratory P1

- Categorical factor: strip/scatter distribution and box plot; violin overlay only when each group has at least five numeric observations.
- Continuous factor: scatter plot.
- The first two declared factors, when both are categorical: a descriptive cell-mean interaction plot (not a fitted interaction model).
- No faceting API is exposed in this release; the former unused `second_factor` plotting argument has been removed. Continuous × categorical and continuous × continuous faceting are not implemented.
- Explicit time/axis variable: sample-linked time-series analysis, using a confirmed sample ID (or, when no sample ID is mapped, a confirmed experimental-unit ID). An optional confirmed sample-name field is shown as a display label and is never used as the identity key.
- Time values with recognized explicit units are converted to seconds while the original value, unit token, conversion factor and row-level parse status are retained. A confirmed variable-role `unit` is the default only for unitless values. Numeric unitless axes can still be ordered, but standardized elapsed time and rates remain unavailable when their unit is unknown. Unsupported units, non-zero unitless values mixed with unit-bearing values, and incompatible mixtures of calendar timestamps and durations are not guessed.
- Sample outputs include an observation-level table, sample/name crosswalk, per-sample time-window summary, adjacent-timepoint changes, sample-timepoint means, and descriptive condition-level summaries. The sample trajectory plot shows individual sample paths. Condition trajectory plots first average observations within each sample/timepoint and then average across samples so samples with denser observations do not dominate. When multiple categorical factors are confirmed and remain constant within each sample, an additional trajectory comparison is generated for the combined condition bundle; samples whose condition changes or is missing are excluded from that combined grouping and remain visible in the sample-level tables.
- Sample summaries report first/last response, endpoint change, elapsed time, monotonicity, descriptive average change per unit time and a fitted linear trend slope/R² where estimable. A sample with only one distinct time point has no estimable change or rate and is not classified as unchanged. Condition trajectories use only samples with repeated time points, so different one-off samples are never stitched into a pseudo-time-course. These metrics characterize the measured response over the observed window; they are not chemical reaction rates, kinetic constants, conversion yields, equilibrium constants or thermodynamic properties.
- Numerical profiles include observation count, missing count, invalid count and basic range/mean. Group balance is reported.

Each generated figure records the response/factor, included and excluded rows, source table row locators, bottom-level plot-data CSV path/hash, image path/hash, Dataset ID, source Artifact IDs and Analysis Run ID. plot_manifest.json contains the annotation Skill status. The report labels all patterns as exploratory and non-causal.

CJK-capable fonts are detected from the host's installed font set and preferred for rendering when available; otherwise DejaVu Sans remains the fallback and the manifest records `CJK_FONT_NOT_AVAILABLE`. A missing CJK font is a rendering limitation, not a successful publication QC.

The first implementation does not yet generate every proposed chart family (for example, all possible faceting layouts, all distribution/diagnostic charts, fitted trend curves or prediction intervals). It generates plots only for explicitly declared variables.

### Sample identity, unit normalization and dynamic response

The sample identity contract is explicit:

- `sample_id` is the stable identifier used to join repeated observations.
- `sample_name` is optional human-readable metadata. It can improve chart labels and reports, but is not a grouping key.
- If neither a sample ID nor a suitable confirmed experimental-unit ID is supplied, per-sample trajectory analysis returns `SAMPLE_IDENTITY_MISSING`; it does not draw one pooled line and pretend it belongs to a sample.
- Samples with conflicting names or condition values are flagged rather than silently merged or assigned one label.

The time-variable role may carry a researcher-confirmed `unit` as its default unit. Values carrying an explicit, recognized time unit take precedence and are converted to seconds. For example, values expressed in seconds, minutes, hours or days are put on one elapsed-time scale. A unitless zero may be treated as the elapsed-time origin when explicit duration values occur in the same column; a non-zero unitless value mixed with unit-bearing values is excluded from standardized-time calculations and reported as `TIME_UNIT_REQUIRED`. If all numeric values are unitless, raw numeric ordering can be plotted, but rates are not reported in physical time units. Original time strings and per-row conversion provenance are retained.

The derived sample tables and figures are exploratory. Observation counts, sample counts and independent experimental-unit counts remain separate. A sample-level linear slope or endpoint change is a descriptive response rate only; it is not a chemical kinetic constant. Determining reaction progress, reaction/no-reaction, conversion or yield requires a validated progress variable and suitable observation window. Thermodynamic conclusions additionally require relevant temperature, composition/activity or equilibrium information and a justified thermodynamic model. pH-only trends do not establish reaction extent or mechanism.

### Statistical inference P2

Implemented initial estimators:

- Two-group independent-sample Welch t-test with group counts, mean difference, standard error, degrees of freedom, p-value, 95% confidence interval and Hedges’ g.
- Multi-group Welch one-way ANOVA; optional pairwise Welch contrasts receive Holm step-down adjusted p-values.
- Paired t-test when the confirmed paired design provides complete pairs under a declared pairing_id.
- OLS with continuous/categorical predictors, explicit categorical reference levels and pre-specified two-variable interactions; coefficients, standard errors, confidence intervals, p-values, R-squared, adjusted R-squared, residual summaries, matrix rank and condition number are reported.
- Rank-deficient or underdetermined models are rejected instead of silently dropping predictors.

Not implemented in this first release: Tukey/Games–Howell post-hoc procedures, robust/clustered standard errors, repeated-measures or mixed-effects models, general non-linear regression, full distribution/normality diagnostics or a general standardized effect-size library. Holm adjustment is currently limited to pairwise contrasts within each requested multi-group test. A p-value is not an independent scientific conclusion. OLS standard errors retain the usual independent-error and model-specification assumptions; inspect residual and condition-number warnings.

### Causal P3

Initial estimator paths:

- Randomized two-arm contrast, optionally adjusted by a pre-specified ANCOVA covariate set.
- Blocked randomized contrast adjusted for the explicitly confirmed block variables through ANCOVA.
- Paired two-condition mean difference when a confirmed pairing_id identifies complete pairs.
- Binary categorical observational contrast with confirmed adjustment covariates, evidence-backed assumptions, empirical overlap screening and an adjusted linear model.

Required assumption records include consistency, no interference and temporal order; observational studies additionally require explicit no-unmeasured-confounding and positivity assumptions. An assumption requires both confirmed true and a non-empty evidence description. This is a recorded researcher assertion, not proof that the assumption is true.

Repeated-measures, cluster-randomized and propensity-score estimators are not implemented. Empirical overlap screening cannot prove positivity. Unsupported or unconfirmed causal questions return ASSOCIATION_ONLY, NOT_IDENTIFIABLE, DESIGN_INFORMATION_MISSING or INSUFFICIENT_DATA, with a warning. No ordinary association/regression result is automatically called causal.

## Figure Annotation Skill integration

Data_analysis does not define or duplicate typography, font sizes, annotation rules, figure dimensions or journal styling. It delegates that responsibility to the existing Figure Annotation Skill.

The adapter accepts:
- DA_FIGURE_ANNOTATION_SKILL: absolute path to the existing Skill's SKILL.md or its directory containing SKILL.md;
- DA_FIGURE_ANNOTATION_COMMAND_JSON: preferred wrapper command as a JSON string array (for example, `["python","path/to/skill_adapter.py"]`). This avoids shell quoting and Windows path parsing ambiguity;
- DA_FIGURE_ANNOTATION_COMMAND: legacy command string, parsed with platform-appropriate quoting when the JSON form is absent;
- DA_FIGURE_ANNOTATION_VERSION: the Skill version to record when known.

The wrapper contract is exactly `WRAPPER --manifest ABSOLUTE_PATH`. It must read and update the same manifest, preserve every generated figure ID, and set `qc_status: "PASS"` on every generated figure only after the existing Skill has completed its own review. A zero exit code, missing figure, partial QC, or absent per-figure status is not a pass. The manifest uses `annotation_contract_version: "1.0.0"`; see `schemas/figure_annotation_manifest.schema.json`. Data_analysis owns only this transport contract, not the Skill's visual rules.

On Windows, prefer the JSON argv variable rather than a shell-like command string.

Equivalent CLI options are --figure-annotation-skill and --figure-annotation-command. Commands are executed without a shell. If the Skill path or wrapper is unavailable, the run remains usable for exploratory analysis, but figure_qc_status is BLOCKED and the final run status is COMPLETED_WITH_FIGURE_QC_BLOCK. A zero exit code without per-figure QC attestations is not a QC pass. No local Skill path is hardcoded.

## Output files

\`\`\`text
results/analysis/
  analysis_plan.json
  study_design.json
  exploratory_summary.json
  statistics_inference.json
  effect_estimates.json
  model_diagnostics.json
  causal_report.json
  analysis_result.json
  analysis_run.json
  EXPLORATORY_ANALYSIS_REPORT.md
  ANALYSIS_REPORT.md
  evidence_package.json
  figures/
    plot_manifest.json
    figure_001.png
    plot_data/
\`\`\`

The Evidence Package reuses scientific-evidence-export@1.0.0. New inference fields are carried as additive fields within the existing statistics_reports item; the contract version and Paper_plan consumer source are not changed. Existing descriptive-statistics exports remain supported.

## Validation status

The operation registry labels the new operations implemented_pending_validation or partial_pending_validation until real CI and known-effect fixtures complete. Synthetic tests are not proof of performance on a researcher's dataset. P1 acceptance additionally needs the researcher's approved real project table and actual Figure Annotation Skill invocation. P2/P3 require successful numerical tests over known-effect and non-identifiable cases. No real research dataset is embedded in production code, documentation examples or test fixtures.
