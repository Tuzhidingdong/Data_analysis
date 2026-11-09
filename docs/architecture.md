# Architecture

## 1. Design objective

Data_analysis is a reusable, project-independent scientific data pipeline. It separates file custody, parsing, standardization, numerical analysis and scientific interpretation. It does not require scientific-paper-agent, but its artifact and evidence outputs should be consumable by that repository.

## 2. Processing layers

1. **Workspace resolver** — uses the project selected by the user or current agent runtime. It must not hard-code a machine-specific path.
2. **Intake and inventory** — bounded-memory traversal, hashes, metadata, sidecar hints, duplicate detection and immutable source registration.
3. **Format identification** — content-signature rules plus extension and contextual candidates. The result includes confidence and unresolved ambiguity.
4. **Reader/adaptor layer** — wraps existing CLI/Python packages behind a stable contract. Optional readers are invoked only when available and required.
5. **Canonicalization** — maps decoded outputs to common Artifact, Dataset, Sample, Experiment, Condition, Observation and AnalysisRun records without erasing vendor-native metadata.
6. **Validation and QC** — schema checks, axis/dimension checks, units, metadata completeness, range checks, duplicate warnings and reproducibility checks.
7. **Numerical analysis** — registered deterministic operations with explicit inputs, configuration, outputs and software versions.
8. **Evidence packaging** — compact summaries and source locators for human or model review.
9. **Scientific synthesis** — LLM-assisted pattern interpretation and cross-dataset reasoning, only when requested or materially useful.

## 3. Component boundaries

- Intake must not interpret scientific meaning.
- A parser must decode and report; it must not decide whether results are scientifically good.
- Canonicalization must preserve original labels and units.
- QC must report rules and evidence; it must not silently exclude observations.
- An analysis operation must be reproducible from recorded inputs and parameters.
- An LLM must not replace a deterministic parser or numerical operation.
- A scientist/author owns scientific acceptance, exclusion and interpretation decisions.

## 4. Adapter contract

A reader adapter should expose:
- adapter_id and adapter_version;
- supported format IDs and variants;
- dependency and executable availability checks;
- input paths and sidecar requirements;
- deterministic configuration and schema version;
- output artifact paths and hashes;
- structured metadata and source locators;
- return code, parse status, assurance and warnings;
- undecoded fields and known limitations.

Recommended parse statuses: parsed, partial, failed, unsupported, ambiguous. Recommended assurance levels: unverified, structurally_validated, compared_with_reference, vendor_verified. Never promote assurance without evidence.

Adapters write only to a task-scoped derived directory. They never alter input bytes. Batch operations should emit one independently attributable result per file.

## 5. Canonical dataset representation

A dataset is a logical unit, not a synonym for a file. A dataset can contain many files, multiple runs, sidecars and linked derived artifacts. An observation can be a row, a spectrum, an image measurement, a time point, a trajectory frame or a calculated property.

Keep high-volume numeric arrays in CSV, Parquet, HDF5, NumPy or another suitable data container. Keep metadata, IDs, analysis parameters, provenance and selected source ranges in structured records. Do not encode large arrays in model prompts.

## 6. Incremental and cached execution

Each source has a content hash. Each analysis has a fingerprint based on input hashes, adapter/operation version, configuration and schema version. A changed input invalidates only outputs that explicitly depend on it. Missing dependency links must be reported as incomplete impact, not guessed.

Cache manifests are not source records and are not scientific decisions. A cache entry is reusable only if all outputs exist and their hashes match.

## 7. Optionality and extensibility

- Format and reader registries are data, not hard-coded routing logic.
- Optional tools are not installed by default.
- Each new adapter is isolated and tested with anonymized or public reference fixtures where possible.
- A parser can be added without changing the canonical schema unless the new modality requires a justified extension.
- Schema versions are explicit. Migrations must preserve old source records and be reproducible.
- Heavy visual inspection, PDF rendering and OCR are opt-in operations.

## 8. Repository layout

- .agents/skills/ — agent instructions.
- docs/ — architecture, parsing, analysis, provenance and policy.
- registries/ — machine-readable format, reader and operation catalogs.
- schemas/ — versioned data contracts.
- src/data_analysis/ — deterministic utilities and adapters.
- tests/ — synthetic fixtures and parser/contract tests.
- examples/ — safe, synthetic example inputs and outputs.
- .github/workflows/ — continuous integration.

Research data belong in a separate project workspace, not this repository.
