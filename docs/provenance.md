# Data Custody, Identity and Provenance

## 1. Source custody

Every user-supplied file is original_as_received, including a file already processed by the researcher. Store exact bytes separately from all generated products. Preserve original path and filename, received time/context, size and SHA-256.

The framework repository contains code and synthetic fixtures only. Data from research projects remain in the project workspace.

## 2. Scientific class versus custody

Scientific source class may be instrument_raw, instrument_export, author_processed, computational_output, ml_output, published_dataset, literature_document, manuscript_asset, other or unknown.

Custody class is original_as_received or generated. These dimensions are independent: an author-processed file can be original_as_received.

## 3. Quality and use states

Do not collapse parsing, data quality, analysis eligibility and manuscript use. Each is tracked independently. A readable file can still be suspect; a valid observation can be outside the current analysis; a poor-quality value can remain useful for diagnosing a failed experiment.

## 4. Identity and relationships

Use stable IDs for artifacts, datasets, samples, experiments/runs, conditions, observations, analysis runs and decisions.

Explicit relationships may include:
- derived_from;
- exact_duplicate_of;
- suspected_duplicate_of;
- same_measurement_as;
- associated_sidecar_of;
- same_sample_or_condition_as;
- supersedes;
- belongs_to_dataset;
- generated_by_analysis.

Exact duplicates are byte-identical according to SHA-256. Similar values, filenames or timestamps are only duplicate hints.

## 5. Append-only decisions

Quality, eligibility, exclusion and use decisions must preserve who/what decided, when, prior state, new state, reason and evidence. Agent observations are not author approval. No data should be deleted because it are unexpected, noisy or inconvenient. Exclusion requires an author decision or a pre-approved study rule.

## 6. Analysis lineage

Every derived output records:
- parent artifact and dataset IDs;
- source hashes;
- operation or parser ID and version;
- configuration and schema version;
- software and dependency versions;
- timestamp and execution environment where relevant;
- output paths and hashes;
- warnings, limitations and assurance state.

If any upstream source changes, only explicitly linked downstream outputs should be marked stale. Missing relationships must be reported as an incomplete dependency map rather than inferred silently.

## 7. Cache integrity

Cache key = source SHA-256 + adapter/operation ID + adapter/operation version + canonical configuration + schema version. Verify that cached output files still exist and their hashes match. A cache hit does not grant scientific approval.
