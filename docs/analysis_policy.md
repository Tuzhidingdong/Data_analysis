# Deterministic Analysis Policy

## 1. Default allocation

Use scripts and numerical libraries for all operations with explicit numerical definitions. Use LLMs for semantic and scientific synthesis when the evidence package is ready.

| Task | Default route | LLM role |
|---|---|---|
| File inventory, hashes, deduplication by bytes | Script | None |
| Format detection and parser routing | Signatures + registry | Clarify genuinely ambiguous context |
| Numeric table parsing | Reader/script | None |
| Axis, unit and dimension validation | Script + unit registry | Explain unresolved scientific meaning only |
| Baseline, smoothing, filtering and normalization | Script | Help select among justified methods when needed |
| Peak detection, integration and fitting | Script | Interpret fitted features and compare conditions |
| Descriptive/inferential statistics | Script | Explain results and limitations |
| Electrochemical/battery metrics | Script | Interpret trends, not recalculate values |
| DFT/MD/ML metrics and trajectory observables | Script | Scientific interpretation and comparison |
| Plotting and export | Script | Suggest figure logic or discuss patterns |
| Cross-dataset pattern summary | Scripted comparison + LLM | Synthesize supported patterns |
| Mechanistic explanation and hypotheses | LLM + researcher review | Explicitly label as interpretation/hypothesis |

## 2. No silent transformations

Do not automatically apply baseline correction, smoothing, normalization, denoising, outlier removal, interpolation, filtering, peak deconvolution or replicate averaging. Each transformation must be a separately recorded analysis operation with:
- input artifact/dataset IDs;
- method and implementation;
- parameters and selected range;
- assumptions and data exclusions;
- software and version;
- output paths and hashes;
- QC warnings and reversibility notes.

Keep the untransformed parsed dataset. Never overwrite a previous analysis output.

## 3. Numerical integrity

- Preserve original numeric strings and original units in parsed source tables.
- Use explicit unit conversion libraries or reviewed conversion tables; record source and target units.
- Refuse dimensionally inconsistent operations.
- Preserve significant precision; do not round intermediate values unless the method requires it.
- Record missing-value policy and distinguish not measured, below detection, censored, parse failure and unknown.
- Do not assume replicates are independent.
- Do not apply statistical tests until sample size, independence, pairing and experimental unit are established.
- Report effect size and uncertainty where appropriate, not only p-values.
- Treat outlier detection as a flag, never an automatic exclusion.
- Distinguish repeated scans, technical replicates and independent experimental replicates.

## 4. Modality-aware analysis registry

Analysis operations should be separate from file readers. One reader may feed several operations, and one operation may consume several formats.

Candidate operation families include:
- generic table validation, joins, grouping, aggregation and uncertainty;
- XRD background estimation, peak search, profile fitting and phase-related calculations;
- IR/Raman baseline, cosmic-ray flags, peak positions, areas and spectral similarity;
- XAS normalization, edge energy, pre-edge, k-space and R-space transforms;
- XPS region integration, calibration and peak fitting;
- CV/LSV/GCD/EIS segmentation, capacities, efficiencies, impedance fits and cycle metrics;
- TGA/DSC onset, mass-loss steps, derivative and enthalpy metrics;
- microscopy calibration, ROI measurement, particle-size distributions and map statistics;
- DFT convergence, energy/force aggregation, geometry metrics and vibrational analysis;
- MD RDF, coordination, MSD, diffusion and time-series summaries;
- ML data split checks, MAE/RMSE/R2, residuals, calibration and uncertainty summaries.

A candidate operation is not implemented until it has a versioned adapter, tests, documented assumptions and explicit units.

## 5. LLM evidence package

Provide only the fields needed for reasoning:
- a short question and study context;
- source-linked dataset/sample/condition definitions;
- a compact summary table and key numerical comparisons;
- selected ranges or peak/feature records, not full arrays;
- analysis method, parameters and versions;
- QC warnings, uncertainty and unresolved metadata;
- references to exact output files and source locators.

Ask for observations, interpretation, alternative explanations, uncertainty and next analysis as separate sections. Any numerical values in the LLM summary must come from the evidence package, not model recalculation.

## 6. Battery-cycle first adapter

The current battery.cycle_metrics implementation accepts normalized step/segment tables with explicit cycle/mode/capacity mapping. Capacity is taken from the final source-order record per segment. If multiple segments are present, their endpoints are summed only after an explicit additive-segment declaration. Current-time integration and automatic step classification are not implemented.

Use da-evidence with --battery-json to package compact cycle trends. It reports first/last complete-cycle discharge capacity, capacity retention relative to the first complete cycle, efficiency summary statistics and a bounded deterministic sample of cycles. Do not send the full cycle table to an LLM by default.

## 7. General descriptive statistics adapter

The `statistics.descriptive` operation is implemented as `da-describe`. It performs streaming grouped summaries using Welford's algorithm and reports counts, missing/invalid values, means, sample standard deviations, standard errors, minima and maxima. Row observations are not assumed to be independent. Replicate-level summaries are only produced as independent units when the user explicitly supplies a replicate column and declares `replicate_kind=independent`. Hypothesis tests and confidence intervals are not included in this first implementation.

## 8. Evidence packaging for descriptive statistics

The evidence package can include `statistics_summary.json` using `da-evidence --statistics-json`. It carries group labels, observation-level descriptive statistics and the explicit replicate classification. Large row-level tables are omitted and group sampling is bounded. The model must not convert row counts into independent sample sizes when the input report marks replicate identity unknown or technical.


## 9. Evidence-grounded hypothesis discovery

Hypothesis discovery is a separate exploratory operation over normalized observations and researcher-confirmed variable roles. It is reader- and modality-agnostic: tabular, spectral, imaging-derived, electrochemical, computational, simulation and machine-learning results can participate after their readers or specialist operations expose comparable, traceable features and outcomes.

- Retain local comparisons, including one observation on each side. Label them as single-observation signals; do not hide them behind a significance or minimum-n gate.
- Generate candidate contrasts for declared categorical factors, monotonic/directional associations for continuous variables, context-stratified contrasts and whole-condition-bundle contrasts when the observations support them.
- For continuous variables with exactly two distinct observations, report only the observed two-point direction/slope. Do not call it a correlation coefficient or a trend estimate. For larger samples, report descriptive rank association without automatically attaching a p-value.
- Each candidate must include its exact source row/observation locators, sample and experimental-unit identifiers when available, local counts, observed direction, evidence grade, alternative explanations, uncontrolled factors, and follow-up evidence that could support or weaken it.
- Observation count is never renamed independent n. A unique sample/unit count is not evidence of independence unless the design explicitly confirms it.
- Report a factor as potentially favorable only when the Analysis Plan declares whether higher or lower response values are preferred. Otherwise use neutral higher/lower wording.
- Compare main-effect patterns with context-stratified patterns. Reversals across contexts must be shown as possible effect modification/confounding, not silently averaged away.
- Keep candidate, researcher-reviewed, supported, contradicted and rejected states distinct. This initial operation emits candidate_unreviewed records only; it does not auto-confirm hypotheses.
- Do not turn an association into a mechanism, causal effect, statistical significance claim or validated scientific conclusion. List counterevidence and practical ways to falsify each candidate.
- Keep all task-specific observations and results in task outputs. The general Skill and policies must not contain specific study/test samples, labels, sample IDs, values, conditions or results.

See docs/hypothesis_discovery.md for the output contract and interpretation boundaries.


## 10. Scientific synthesis is mandatory; a signal list is not a hypothesis report

The deterministic Hypothesis Discovery operation is a screening/evidence-index stage. Its pairwise candidates are not the final scientific deliverable. The caller/Skill must run a separate scientific reasoning pass over the normalized data, variable semantics, study context, descriptive results, condition profiles, candidate signals and exact source locators.

The synthesis pass must:

1. **Build a scientific mental model.** Read the confirmed research question, system description, variable meanings, units, experiment/computation protocol metadata and known constraints. Search the active project for existing researcher-authored context and hypotheses. Distinguish researcher-supplied facts, existing domain knowledge and model-generated ideas.
2. **Explore independent lenses.** Consider primary factor effects; conditional interactions and effect reversals; dose/response or concentration gradients; thresholds, saturation, optima and nonlinearity; competing pathways/trade-offs; time/order/history when estimable; batch/date/run and measurement artifacts; outliers and subgroup structure; cross-modal links; and physical/chemical/biological/computational constraints when relevant to the discipline.
3. **Join signals into hypothesis families.** Do not print every level-pair contrast as a distinct hypothesis. Merge repeated observations that point to the same scientific explanation, retain distinct sub-hypotheses when their predictions differ, and use local/one-vs-one signals as leads rather than independent proof.
4. **Adversarially test each idea.** Retrieve the exact supporting observations and the strongest counterexamples. Check whether the pattern persists in matched contexts, reverses in other strata, depends on another factor, or is explainable by batch, sample selection or measurement. A hypothesis that is merely not contradicted is not automatically supported; state its positive evidence and its main unresolved alternatives.
5. **Make predictions.** State what should happen in a new or deliberately varied condition if the hypothesis is true, what should happen under a competing explanation, and which smallest next measurement/experiment discriminates them.
6. **Rank by scientific value.** Explain each priority using explanatory scope, evidence coherence, reproducibility across independent contexts/units (when known), ability to distinguish alternatives, novelty relative to existing knowledge and practical testability. Keep these dimensions separate from evidence grade. Never treat a ranking score as probability or certainty.
7. **Write a narrative report.** The first pages contain a concise synthesis and distinct hypothesis cards; raw candidate inventories belong in an appendix or machine-readable files. A completed task must not present a 300-row pairwise table as its main intellectual output.

Required outputs are `SCIENTIFIC_HYPOTHESES_REPORT.md` (and HTML when the existing workflow supports it), structured hypotheses with evidence/counterevidence/predictions, links to exact data and a short prioritized validation plan. If an LLM synthesis stage cannot run, mark the task `SCIENTIFIC_SYNTHESIS_REQUIRED`; do not describe the deterministic signal index as completed scientific discovery.

Hypotheses may be empirical, mechanistic, interaction/conditional, measurement-artifact or experimental-design hypotheses. Mechanistic explanations must be grounded in explicit scientific context or clearly marked as provisional domain reasoning. Never invent a mechanism just to make a pattern sound scientific.
