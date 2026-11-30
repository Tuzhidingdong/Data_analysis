# Hypothesis Discovery and Scientific Synthesis

## Purpose

Hypothesis Discovery is not a bulk pairwise comparison report generator. It is a staged scientific reasoning workflow that uses deterministic analysis to locate evidence and uses scientific synthesis to create, challenge and prioritize genuinely testable explanations.

A small local contrast—including one observation at each level—can start a hypothesis. It is retained as a low-evidence lead, not discarded by a minimum-n threshold. However, a pairwise difference is not yet a useful scientific hypothesis. Many related contrasts should usually be combined into a smaller number of explanatory hypothesis families.

## Reader- and modality-independent input

The method consumes:
- normalized observation/feature records produced by any validated reader or specialist operation;
- researcher-confirmed variable roles and units;
- sample, experimental-unit, replicate, time, batch/run and condition relationships when available;
- the confirmed Study Design and Analysis Plan;
- scientific context, system description and variable semantics when supplied by the researcher or recorded in the project;
- deterministic statistics, pattern signals, condition profiles and exact source locators.

The original file format is irrelevant after a trustworthy, traceable feature/observation representation exists. Excel, CSV, spectra, images, electrochemical curves, computational chemistry, molecular dynamics and machine-learning outputs can all feed the same reasoning workflow.

## Stage 1 — deterministic signal index

The executable operation should:
- preserve local categorical contrasts, including 1-vs-1 signals;
- screen declared continuous predictors, using two-point direction only when n=2 and rank association only when the number of valid points permits it;
- compute within-context contrasts and surface reversals;
- retain full condition profiles as profiles rather than exhaustively comparing every possible bundle with every other bundle;
- link each signal to source rows/observation IDs and available sample/unit IDs;
- distinguish observation n from independent-unit n;
- report missing values, units, unknown semantics and confounders.

The code-generated candidate index is a navigation and evidence retrieval aid, **not the scientific hypothesis deliverable**. A deterministic triage score only orders review; it is not a probability, p-value or truth score. Multi-factor profiles that differ in several dimensions should not be described as a single-factor effect.

## Stage 2 — scientific context reconstruction

Before proposing mechanisms, inspect only the active project and the researcher-supplied context for:
- system/material/organism/model/process being studied;
- what each response and predictor physically or computationally means;
- units, ranges, valid operating regimes and known measurement limits;
- experimental or computational sequence, preparation, environment, instrument and batch/run differences;
- researcher-stated objectives, established findings and open questions.

Keep three categories distinct:
1. researcher-confirmed facts and semantics;
2. generally established domain knowledge used to interpret those facts;
3. new model-generated hypotheses.

Do not invent missing sample history, variable meaning, unit, intervention, protocol or mechanism. When context is insufficient, still formulate empirical hypotheses, but explicitly say what mechanistic interpretation remains unresolved.

## Stage 3 — generate distinct hypothesis families

Explore more than main-effect differences. Use the lenses that are applicable to the actual variables and modality:

1. **Main directional relationships:** what changes with an exposure, factor or feature?
2. **Conditional relationships:** does the direction or magnitude depend on another recorded condition?
3. **Interaction/synergy/antagonism:** do combined conditions appear different from what their separate patterns suggest? Describe the observed combination first; do not claim a formal interaction unless a justified model/design is available.
4. **Dose-response and gradients:** is there a trend, threshold, plateau, saturation, optimum or U-shaped response?
5. **Competing pathways and trade-offs:** do two measured outputs move in opposite directions, or do different conditions appear to favor different outcomes?
6. **Time, order and history:** only when the design supports a valid temporal comparison; cross-sectional ordering must not be mistaken for within-sample dynamics.
7. **Batch, date, preparation and measurement effects:** could an apparent scientific effect arise from run structure, sample selection, instrument/calibration or protocol drift?
8. **Outliers and subpopulations:** are unusual samples informative about a hidden subgroup, transition, regime or failure mode?
9. **Cross-modal or cross-feature relationships:** do independent measurement families or derived features tell a consistent story?
10. **Physical/domain constraints:** do conservation laws, charge/mass balance, thermodynamic/kinetic limits, geometry, known model constraints or established domain knowledge suggest a testable explanation?

Do not force lenses that the data cannot support. It is acceptable to generate many distinct hypotheses, but not to generate many restatements of the same pairwise difference. Deduplicate into families by their underlying explanation and predictions, not just identical wording.

## Stage 4 — adversarial evidence review

For every candidate family, complete all of the following:

- **Observation:** what is directly present in the data?
- **Hypothesis:** what relationship or process could explain it?
- **Evidence:** which exact observations, samples, source locators and comparisons support it?
- **Counterevidence:** which observations weaken, reverse or fail to follow the pattern?
- **Scope:** under which recorded contexts does it appear, and where does it fail?
- **Confounding:** what else changes at the same time?
- **Alternative explanation:** what competing scientific, measurement or design explanation could create the same pattern?
- **Prediction:** what would the hypothesis predict for a not-yet-observed condition or measurement?
- **Falsification:** what observation would clearly weaken or reject it?

A hypothesis that is merely compatible with the data is not automatically supported. Positive evidence, negative evidence and unresolved explanations must be shown separately. Never hide a direction reversal by averaging across contexts.

## Stage 5 — rank scientific value, not p-values

Prioritize hypotheses using a transparent qualitative assessment of:
- explanatory reach (does one idea organize several otherwise disconnected observations?);
- evidence coherence and consistency;
- support across contexts or independent units, where such units are actually known;
- ability to distinguish competing explanations;
- novelty relative to the confirmed project context and established domain knowledge;
- feasibility and information value of the next experiment/analysis.

Keep evidence grade separate from scientific priority. A low-n but highly discriminating signal may deserve a validation experiment, while a large but confounded group difference may have low explanatory value. Do not use statistical significance as the gate for exploratory hypotheses, and do not turn priority into a probability.

## Hypothesis card contract

Each meaningful hypothesis card must contain:

- concise, falsifiable title and statement;
- type: empirical, mechanistic, conditional/interaction, dose-response, measurement-artifact, or design/batch;
- scope and conditions;
- status: candidate_unreviewed until reviewed;
- evidence grade and a separate scientific-priority rationale;
- exact support (sample/observation ID, display name if available, condition, outcome/features, source locator);
- exact counterevidence and context reversals;
- competing explanations;
- predicted observations under this hypothesis versus alternatives;
- minimum discriminating validation experiment or additional data;
- explicit support and refutation criteria.

Do not call an outcome direction beneficial unless the plan explicitly declares the preferred direction. Separate descriptive statements (e.g. higher/lower) from desirability.

## Required deliverables

The main user-facing output is:
- \`SCIENTIFIC_HYPOTHESES_REPORT.md\` (plus HTML when available): narrative synthesis, prioritized hypothesis cards, counterevidence and validation plan.
- \`scientific_hypotheses.json\`: structured hypothesis families and exact provenance.
- Existing \`hypothesis_discovery.json\`, \`hypothesis_candidates.csv\` and \`condition_profiles.csv\`: supporting signal/evidence index, not the main report.

The report should read like a scientist's reasoning notebook rather than a statistical export. Put a short synthesis and top hypotheses first; retain raw signals and full sample tables in appendices. If scientific LLM synthesis has not been performed, clearly mark \`SCIENTIFIC_SYNTHESIS_REQUIRED\` and never present the signal index alone as completed discovery.

## Safety and generality

- Never fabricate results, scientific context, variable semantics or sample identities.
- Never present observational associations as causal effects.
- Never let small-n signals masquerade as replication or significance.
- Keep hypotheses provisional until a researcher reviews them.
- General Skill/docs/source/tests must not contain task-specific samples, IDs, measured values, condition names or findings. Task-specific hypotheses belong only in the task's project-contained output directory.
- This process is independent of the source file format and can consume outputs from any validated reader or modality-specific feature extractor.
