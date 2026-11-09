# Cross-modal scientific evidence linking

## Purpose

The cross-modal linker associates existing analysis reports for the same declared sample and condition. It does not parse raw spectra or perform scientific interpretation. Its job is to construct a compact, traceable evidence map that can be reviewed by a researcher or supplied to the LLM synthesis stage.

## Manifest contract

The user supplies a JSON manifest with:
- study_id
- unique record_id per report
- modality: xrd, xanes, eis, statistics or battery
- report_path: relative to the manifest directory
- explicit sample_id and condition_id
- optional replicate_id

Paths that escape the manifest directory are rejected. Each linked report must have a recognized operation ID and source hash. Source reports are never modified.

## Link rules

The key is exactly (sample_id, condition_id, replicate_id). Different conditions and different explicit replicate IDs are kept separate. If replicate_id is missing, records can be associated at sample/condition level, but the output marks replicate alignment as not asserted. It does not establish independent experimental units.

The output reports:
- matched groups containing two or more different modalities
- unmatched groups containing only one modality
- the reports, analysis IDs, source hashes and compact summaries in each group
- manifest and report hashes for provenance

No Pearson/Spearman correlation, hypothesis test, causal inference or physical-coupling claim is made. These require a scientifically appropriate analysis plan and sufficient independent observations.

## Commands

\`\`\`bash
da-crossmodal --manifest metadata/study_manifest.json --output results/cross_modal_evidence.json
da-evidence --cross-modal-json results/cross_modal_evidence.json --question "Compare modalities by condition" --output results/evidence_package.json
\`\`\`

## Interpretation guardrails

1. Compare only records sharing the explicit link fields.
2. Separate within-sample multimodal agreement from across-sample trends.
3. Do not pool unmatched replicate IDs.
4. Explain disagreements and alternative explanations; do not infer causation from co-occurrence.
