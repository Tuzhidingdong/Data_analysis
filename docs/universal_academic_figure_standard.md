# Universal Academic Standard for Scientific Figures

Version: 1.0.0  
Status: normative baseline for every plotting modality supported by Data_analysis

## 1. Scope and precedence

This standard defines scientific validity and evidential integrity. It does not prescribe one journal's visual dimensions or typography. The project visual rules are defined separately in data_analysis_figure_style.md. When the two standards appear to conflict, scientific meaning and source fidelity take precedence over appearance.

## 2. Non-negotiable integrity rules

1. Plot only values traceable to an identified source artifact or reproducible analysis output.
2. Never fabricate, silently infer, selectively remove, or cosmetically alter measurements, methods, sample sizes, conditions, uncertainty, calibration, or statistical significance.
3. Preserve original bytes and source acquisition order. Any display ordering, filtering, smoothing, baseline correction, normalization, unit conversion, or sign convention must be explicit and recorded.
4. Distinguish measured observations, deterministic derivations, statistical estimates, and scientific interpretations.
5. A plot must not imply a measurement or calculation that was not performed.
6. An image may not be duplicated, stretched non-uniformly, or selectively edited in a way that changes scientific meaning.

## 3. Data identity and provenance

Every figure must be traceable to:
- stable source artifact ID(s), source SHA-256 hash(es), and dataset ID;
- Analysis Run ID, operation ID/version, and canonical plot preset or explicit Plot Plan;
- all applied transformations, filters, exclusions, conversions, and display-order changes;
- software versions, style profile ID/version/hash, physical canvas size, export parameters, and output hashes;
- warnings, declared assumptions, and preflight result.

The complete record is stored in figure_manifest.json (or the figure-specific equivalent). It is not copied wholesale into the Agent conversation. The Agent receives only the compact summary and non-PASS deltas.

## 4. Axes, quantities, units, and transformations

- Every quantitative axis must identify the physical quantity and its physical unit. Dimensionless status must be explicit in Plot Plan/Manifest metadata, but the visible axis label must omit placeholder units such as `(-)`, `(1)` or `(dimensionless)`; label the quantity itself (e.g. `Cycle`).
- Unknown or conflicting units are a hard failure. Never guess a unit from magnitude, filename, or visual appearance.
- Logarithmic axes must be declared and visually identifiable. Non-positive values on a logarithmic axis must be rejected or explicitly handled; never silently discarded.
- Sign changes, axis inversions, offsets, normalization, scaling, sorting, and unit conversions must be recorded in the Plot Plan and Manifest.
- Axis limits must not be selected to conceal inconvenient observations or exaggerate an effect. A cropped range is allowed only when it preserves context and is not misleading.
- Physical scale bars require verified calibration, including the calibration source and unit.

## 5. Replicates, uncertainty, and statistics

- Distinguish independent experimental units, technical replicates, repeated measurements, and individual observations.
- Never treat technical repeats or multiple points from one sample as independent experimental replicates.
- Any mean, median, fitted trend, confidence interval, hypothesis test, or uncertainty band must identify the underlying observations, aggregation rule, sample size n, and method.
- If an error-bar type is not declared, do not guess. Render the observed points without error bars and emit WARN: raw_points_only_no_error_bar_defined.
- If replicate independence is unclear, do not aggregate observations or calculate inferential statistics. Preserve the points and emit a warning describing the ambiguity.
- If an error bar is requested but its definition or source values are absent, do not synthesize it.
- Excluded or flagged observations remain in source custody and require a recorded reason and an author-approved rule or decision.

## 6. Missing information and deterministic decisions

| Condition | Required behavior |
|---|---|
| Axis quantity/unit unknown or incompatible | FAIL; stop the affected plot |
| Required data column missing or ambiguous | FAIL; do not substitute another column |
| Sample/condition identity is necessary but unresolved | NEEDS_AUTHOR_INPUT |
| Error-bar type not supplied and no error bar is required by the request | Plot raw observations; WARN |
| Replicate independence unclear | Do not aggregate; WARN |
| Optional fitting curve not supplied | Plot measured data only; no inferred fit |
| Source hash changes during rendering | FAIL |
| Authoritative calibration unavailable for a scale bar | FAIL for that calibrated figure |

A warning is not approval. It allows safe rendering without blocking the whole analysis run; the warning remains attached to the figure.

## 7. Assurance states

- PASS: all applicable deterministic checks passed.
- WARN: the output is usable for review but has a documented limitation.
- FAIL: the output violates a hard scientific or technical requirement.
- NEEDS_AUTHOR_INPUT: a material scientific choice cannot be derived from source evidence or an approved preset.
- NOT_APPLICABLE: the check does not apply to this figure.
- NOT_CHECKED: the check requires evidence or a tool not available in the current run.

## 8. Human review boundary

Automated checks can verify provenance, units, dimensions, file integrity, typography, and measurable layout collisions. They cannot fully judge whether the figure tells the correct scientific story, whether the chosen view is appropriate, or whether visual emphasis is misleading in context. Publication delivery therefore retains a visual review gate. Draft generation may continue with warnings and compact Agent summaries.
