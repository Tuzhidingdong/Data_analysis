# Migration Backlog — Architecture Redesign v2

**Date:** 2026-11-09  
**Target branch:** docs/architecture-redesign-v2  
**Status:** proposed execution backlog based on the static inventory in current_module_inventory_v2.md.

## Guiding rule

Migrate by compatibility layers, not by replacing working scientific code. Every stage keeps the current CLI and output files usable until parity is demonstrated. New abstractions must reduce integration cost without hiding scientific choices.

## M0 — Repository audit and freeze baseline

**Status: static inventory completed; runtime baseline incomplete.**

- [x] Inventory source modules, tests, schemas, registries, CLI scripts, CI and packaging.
- [x] Record implementation/candidate/planned counts.
- [x] Identify missing core contracts and migration risks.
- [ ] Run full test suite in a runner-backed environment and record exact environment/result.
- [ ] Resolve current CI runner-allocation failure without interpreting a skipped run as a code failure.
- [ ] Capture a baseline of current CLI help and representative synthetic outputs (JSON keys, CSV headers, file names).
- [ ] Record hashes of baseline fixture outputs for later parity checks.

**Exit gate:** a reproducible baseline report exists; test execution status is explicit.

## M1 — Contracts before plugin loader

Priority: **P0**. No scientific algorithm replacement in this phase.

**Progress (2026-11-09):** the first additive contract skeleton, three registry JSON Schema documents, standard-library structural registry validator, CLI entry point and CI validation step have been committed. Four parsers are wrapped by `TabularAdapter`, `XrdAdapter`, `XasAdapter` and `EisAdapter`: delimited tables, 1D XRDML/generic XY, XDI and generic/Gamry EIS. Each emits shared ParseResult records with source/output hashes, metadata and explicit warnings; exact-ID selection is available through the built-in registry and `da-list-adapters`. Compatibility tests compare wrapper outputs with direct legacy parser outputs. Remaining work: execute tests in a runner-backed environment, decide whether to add full JSON Schema runtime validation to the dev extra, and run the parity tests in a runner-backed environment. The adapter facade is now implemented for the current parsing core. Further adapter additions are paused; the next development milestone is the minimal local workflow runtime, not more interface refinement.

Create a small core/contracts (or equivalent) with versioned, typed structures:

1. AdapterDescriptor: id, version, supported format IDs/variants, dependency requirements, capabilities, validation assurance and limitations.
2. CapabilityCheck: available/unavailable, reason, detected version, executable path or package version where safe.
3. ParseResult: status, assurance, source artifact IDs/hashes, outputs, metadata, source locators, warnings, undecoded fields and diagnostics.
4. OperationDescriptor: operation ID/version, input/output schema, required capabilities, parameters and scientific assumptions.
5. AnalysisResult: run ID, inputs, configuration, software identity, outputs/hashes, metrics and QC findings.
6. TaskResult: task ID, state, timestamps, exit code, result references and failure details.

Requirements:
- Status and assurance are separate axes. A partial parse can be structurally valid for its decoded subset but must not be represented as a complete parse.
- Unknown units remain unknown; no magnitude inference.
- Preserve source order and source locators unless an operation explicitly declares a transformation.
- Errors are structured; partial outputs and diagnostics remain attributable.
- JSON serialization is deterministic and schema-versioned.
- No hard dependency on Pydantic is required for v1; choose standard-library dataclasses + JSON Schema validation or Pydantic only after dependency/license/compatibility review.

**Exit gate:** contract unit tests and JSON examples pass; existing modules remain unchanged and can be wrapped.

## M2 — Registry validation and adapter facade

Priority: **P0**.

- Define JSON Schema for formats/readers/operations registries.
- Validate unique IDs, known cross-references, status values and required fields at startup/CI.
- Separate format, reader, and adapter concepts: a reader is an upstream tool; an adapter is this project's integration contract.
- Implement a built-in adapter registry first; add Python entry-point discovery only after the built-in API is stable.
- Make optional dependency detection lazy and explicit. No automatic installation.
- Provide adapter capability probes that never parse user data merely to check availability.
- Wrap existing tabular, XRDML, XDI, EIS and OpenReadout routes one by one.
- Keep current console commands as compatibility facades.

**Exit gate:** registry validation is automated; at least tabular + one modality adapter run through the same facade and produce equivalent legacy outputs.

## M3 — Canonical data model v1

Priority: **P0/P1**, in parallel with M2 design, but do not force all legacy reports into a new schema at once.

Minimum entities:
- Artifact
- Dataset
- Sample
- Experiment or MeasurementRun (choose one stable term and document its relation)
- Condition
- Observation
- Relationship
- AnalysisRun
- Decision

Add WorkflowRun/TaskRun only with M4, when runtime state semantics are known.

Rules:
- IDs are stable and relationships explicit.
- Relationship records include assertion source/type, evidence, status and qualifiers.
- An agent-suggested link is never silently promoted to confirmed.
- Replicate identity and statistical independence remain distinct.
- Preserve vendor-native metadata and source locators.
- Schema migration is additive and includes old-to-new mapping; never rewrite original source artifacts.
- Avoid duplicating the same metadata in both free-form JSON blobs and normalized entity fields without a defined authority rule.

**Exit gate:** sample/condition/run relationship examples validate; legacy Artifact/Dataset/Observation/AnalysisRun/Decision records can be mapped losslessly or with explicit unmapped-field reports.

## M4 — Local workflow runtime

Priority: **P1**, only after M1 task contracts.

**Progress (2026-11-09):** a sequential local DAG engine and JSON CLI are implemented. The engine validates dependencies/cycles, persists task specifications and attempt history, hashes inputs/outputs, supports resume and downstream invalidation, blocks partial dependencies by default, verifies source immutability, and confines paths to the project root. The CLI executes four explicit parser adapters, seven registered scientific analysis operations (XRD profile, XANES normalization, EIS metrics/plots/explicit Randles fitting, battery cycle metrics and descriptive statistics), and a compact evidence-package terminal operation. Dependency outputs can be selected by exact task ID + relative file path with hash verification. Operation IDs/versions are synchronized with `registries/operations.json`; an EIS parse → metrics → evidence example is checked in. End-to-end tests cover EIS, XRD, XAS, battery, statistics and evidence packaging. CI execution is still blocked before any job step by the repository runner allocation failure; tests must not be reported as passing until a runner executes them. Parallel execution remains intentionally deferred.

- Validate a directed acyclic graph before execution.
- Define task states: pending, ready, running, succeeded, partial, failed, skipped, cancelled, stale.
- Persist task input/output references, config, versions, timestamps and exit diagnostics.
- Support resume and explicit retry; retries must not overwrite prior task records.
- Invalidate only downstream tasks reachable through declared dependencies.
- Cache key includes source hashes, adapter/operation versions, config, schema version and relevant environment identity.
- Verify output hashes on cache reuse.
- Keep SQLite as a rebuildable local index, not the only durable record.
- Keep JSON/JSONL and file artifacts portable and inspectable.
- No distributed scheduler or network service in v1.

**Exit gate:** implementation and EIS end-to-end example are in place; pending runner-backed tests, then a real sample-data execution demonstrating resume and downstream invalidation.

## M5 — EIS pilot integration

Priority: **P1**, chosen as the first external specialist integration because the current EIS module already provides a baseline.

- Define a narrow impedance adapter capability contract.
- Audit exact upstream versions, licenses, transitive dependencies and API surface before adding any dependency.
- Keep current parser, metrics and explicit Randles fitting available.
- Compare specialist fit outputs only when circuit topology, weighting, bounds, initial guesses, sign convention and units are equivalent.
- DRT is an optional operation, never automatically run.
- Do not infer equivalent circuit topology.
- Add public/synthetic fixtures first; add a private real instrument fixture only when supplied and authorized.
- Record numerical tolerances and explain non-equivalent algorithms rather than forcing false parity.

**Exit gate:** adapter can be selected explicitly; baseline outputs remain stable; specialist result includes full method/config/version and comparison report.

## M6 — XAS and XRD specialist pilots

Priority: **P2**.

- XAS: evaluate xraylarch for Athena projects, XAFS/EXAFS and advanced workflows; preserve current XDI/XANES normalization path.
- XRD: evaluate NOMAD Measurements / FAIRmat readers / xrayutilities only for exact vendor variants; preserve XRDML and XY routes.
- Use trusted export/reference files and report deviations.
- Keep calibration, wavelength, geometry, edge/normalization ranges and background assumptions explicit.
- No claim of general vendor support from one fixture.

**Exit gate:** per-format validation record and documented capability boundary.

## M7 — Battery and broader modality adapters

Priority: **P2/P3**.

- Compare cellpy, BEEP and PyProBE against current battery metric outputs and input conventions.
- Evaluate ixdat/yadg for electrochemical acquisition formats where relevant.
- Add microscopy, thermal, molecular dynamics, DFT and ML outputs only in response to actual user data needs.
- Keep heavy image inspection, PDF rendering and OCR opt-in and task-scoped.
- Do not turn the broad format registry into a promise to support every vendor format.

**Exit gate:** each adapter has a declared supported format/version matrix, fixtures, provenance and known limitations.

## M8 — Packaging, docs and release readiness

- Document supported Python versions and optional extra matrix.
- Add registry/schema validation to CI.
- Add dependency constraints or a lock strategy appropriate for library consumers.
- Check licenses of direct and transitive dependencies before bundling or redistributing.
- Decide project license with repository owner; no license is inferred by this plan.
- Add migration guide and deprecation policy.
- Provide a machine-readable capability report distinguishing implemented, candidate, available, tested and reference-validated.

## Immediate next implementation slice

The batch-processing MVP is now implemented on the development branch; the immediate remaining gate is runtime verification and real-data use, not more architecture work.

**Progress (2026-11-10):** a shared-workflow batch runner has been added on top of the existing DAG engine. It accepts one reusable workflow template plus unique sample IDs and scalar per-sample variables; validates all rendered workflows before execution; assigns isolated workflow run IDs; continues after individual sample failures; writes a batch state and compact summary after each sample; and resumes the same batch without reusing invalidated task outputs. A `da-run-batch` CLI entry point, example manifest, Skill guidance and tests are being added. Runtime test execution remains pending due the GitHub Actions runner-allocation issue.

- [x] Add batch manifest and explicit sample variable substitution.
- [x] Run each sample in an independent workflow state/output namespace.
- [x] Continue the batch after a sample-level failure.
- [x] Persist a resumable batch state and summary after every sample.
- [x] Reuse the underlying workflow input/output hash checks.
- [x] Add a CLI entry point, example and user-facing guide.
- [x] Add tests for failure isolation, resume, duplicate IDs, invalid variables and immutable batch definitions.
- [ ] Execute batch tests and the full suite in a runner-backed environment.
- [ ] Exercise the workflow on a small real research batch and gather usability feedback.

After this MVP is verified, the next practical slice is a concise, actionable QC summary across batch samples (parse completeness, analysis state, warnings and missing metadata). Do not add parallel execution or automatic sample discovery until real use demonstrates the need.

## Decisions intentionally left open

- Project license.
- Whether Pydantic is justified versus standard-library contracts.
- Exact upstream versions and licenses for impedance.py, xraylarch, NOMAD/FAIRmat readers and battery libraries.
- Whether SQLite is accepted as a rebuildable local index.
- Which real EIS/XRD/XAS instrument files will be used for private validation.
- Whether third-party CLI adapters beyond OpenReadout are acceptable.

These are explicit gates, not reasons to block the contract skeleton.


## M4 — Cross-modal evidence in the workflow runtime

**Status (2026-11-09): first vertical slice implemented; runtime verification pending.**

- [x] Expose `evidence.cross_modal_link` as an explicit `analysis.run` workflow operation.
- [x] Keep the manifest researcher-authored and require explicit sample, condition and optional replicate IDs.
- [x] Preserve manifest-relative report paths and the existing path-containment checks.
- [x] Emit the linked evidence report as a declared task output so downstream `evidence.package` can consume it.
- [x] Register the operation and add a runnable example plus an end-to-end workflow test.
- [ ] Execute the new end-to-end test and full test suite in a runner-backed environment.
- [ ] Validate one real study manifest against reports generated from actual instrument exports.

**Scope boundary:** this slice links existing reports; it does not generate manifests by guessing sample identity, perform cross-sample statistics, or claim causality. Dynamic manifest generation and multi-sample fan-out remain later capabilities, not prerequisites for using the current workflow.
