# Data_analysis Architecture Redesign v2

- Status: design proposal; not an implementation claim
- Date: 2026-11-09
- Target repository: `Tuzhidingdong/Data_analysis`
- Design principle: reuse mature scientific tools behind stable contracts; own data custody, orchestration, provenance, evidence and scientific-use policy.

## 1. Executive decision

Data_analysis should evolve into a lightweight, project-independent **scientific data integration and analysis framework**. It should not attempt to become a replacement for every instrument vendor reader, spectroscopy package, electrochemistry package or materials-science platform.

The framework owns:

1. immutable source intake and inventory;
2. conservative format identification and explicit parser routing;
3. a stable canonical data and metadata model;
4. adapters around specialist readers and analysis libraries;
5. reproducible task execution, dependency tracking and cache invalidation;
6. modality-aware QC and explicit scientific-use decisions;
7. cross-modal evidence assembly and compact outputs for human/LLM review.

Specialist libraries own numerical algorithms where they are mature, maintained, license-compatible and callable through a stable API or CLI. Data_analysis wraps these tools; it does not silently fork or reimplement them.

The framework remains script-first and local-first. A database server, cloud service, GUI, distributed scheduler or full scientific workflow platform is not a prerequisite.

## 2. Non-goals

The project will not:

- replace Larch, impedance.py, cellpy, NOMAD, AiiDA, pymatgen or instrument-vendor software;
- claim universal support for a modality based on one example file;
- infer sample identity, replicate independence, measurement conditions or causal relationships from filenames or numerical similarity;
- automatically smooth, baseline-correct, normalize, filter, interpolate, remove outliers or average replicates;
- require every optional analysis (DRT, K-K, image rendering, page inspection, advanced fitting) on every task;
- store research data in the Git repository;
- send raw high-volume arrays or images to an LLM by default;
- turn every possible analysis into a mandatory workflow step.

## 3. Architecture and responsibility boundaries

### 3.1 Logical layers

| Layer | Responsibility | Owns | Must not do |
|---|---|---|---|
| L0 Workspace | Resolve user-selected project root and output policy | workspace config | hard-code machine paths |
| L1 Intake & custody | Inventory, hash, identify exact duplicates, register sidecars | original bytes, intake records | alter source bytes or infer scientific quality |
| L2 Format & adapters | Identify format candidates; route to parser plugins | format/reader capability metadata | equate extension with verified format |
| L3 Canonical model | Represent artifacts, datasets, samples, experiments, conditions, observations and relations | stable IDs and typed metadata | discard vendor-native fields |
| L4 Workflow runtime | Execute dependency graph, record state, cache and rerun | task state and execution records | make scientific decisions |
| L5 Analysis & QC | Invoke deterministic operations and specialist libraries | method configuration, outputs and QC findings | silently exclude or transform data |
| L6 Evidence & cross-modal | Link source-backed results and produce compact evidence packages | evidence references and relationship assertions | infer causal mechanisms |
| L7 Scientific reasoning | Optional model-assisted comparison and interpretation | explicitly labeled interpretations/hypotheses | replace numerical computation or author approval |

### 3.2 Core boundary rules

- **Reader:** decodes bytes and reports what it could decode. It does not decide whether the measurement is scientifically acceptable.
- **Canonicalizer:** maps decoded structures to common concepts while preserving native metadata and source labels.
- **QC operation:** reports named checks, values, thresholds, severity and evidence. It does not mutate data or decide scientific inclusion.
- **Analysis operation:** is deterministic where feasible, has explicit inputs/configuration/outputs, and records software and method versions.
- **Workflow runtime:** schedules operations and tracks state; it has no scientific authority.
- **LLM:** consumes selected evidence summaries and source locators; it must separate observation, calculation, interpretation and hypothesis.
- **Researcher:** retains authority over scientific acceptance, exclusion, replicate definitions and interpretation.

## 4. Canonical data model

The existing Artifact, Dataset and AnalysisRun concepts should be retained and extended rather than replaced wholesale.

### 4.1 Entities

| Entity | Meaning | Typical relationships |
|---|---|---|
| Artifact | One exact file or generated output, identified by content hash and custody | derived_from, associated_sidecar_of |
| Dataset | A logical collection of artifacts and/or observations | contains_artifact, contains_observation |
| Sample | Physical or computational sample identity | belongs_to_experiment, has_condition |
| Experiment | A study or experimental campaign | has_run, uses_protocol |
| MeasurementRun | One acquisition or computational execution event | measures_sample, generated_artifact |
| Condition | Explicit experimental state or parameter set | applies_to_sample/run |
| Observation | A source-locatable datum, spectrum, image measurement, cycle, frame or property | observed_in_run, derived_from |
| AnalysisRun | One invocation of a named operation with configuration and outputs | consumes, generates |
| Decision | Append-only quality, eligibility, exclusion or use decision | concerns_artifact/dataset/observation |
| Relationship | Typed, qualified link between entities | subject, predicate, object, evidence |
| WorkflowRun | One execution of a DAG and its task states | contains_task_run |
| TaskRun | One node execution, status and attempt | consumes, generates |

### 4.2 Relationship model

Relationships should be first-class records, not only arrays of IDs embedded in artifacts. Minimum fields:

- `relationship_id`, `subject_id`, `predicate`, `object_id`;
- `assertion_type`: `explicit_user`, `source_metadata`, `deterministic_rule`, `agent_suggested`;
- `confidence` only where a meaningful calibrated score exists; do not invent numeric confidence;
- `evidence_artifact_ids` and optional source locators;
- `asserted_by`, `asserted_at`, `status` (`proposed`, `confirmed`, `rejected`, `superseded`);
- optional qualifiers such as replicate role, time interval, cycle index, SOC, temperature, electrode, batch and protocol.

An agent-suggested relationship must never be treated as confirmed. Exact byte identity can be deterministic; sample equivalence and replicate alignment generally require explicit metadata or researcher confirmation.

### 4.3 Scientific identity dimensions

Do not collapse these concepts:

- sample identity;
- sample preparation / processing history;
- experiment and measurement run;
- condition and timepoint;
- technical repeat / repeated scan;
- independent experimental replicate;
- instrument and acquisition configuration;
- derived analysis and processing history.

The current cross-modal key `(sample_id, condition_id, replicate_id)` remains a valid conservative minimum. It is not sufficient as the long-term universal identity model. Extend it with explicit relationships and qualified dimensions; preserve the current behavior until migration tests demonstrate equivalence.

### 4.4 Observation and array representation

Use metadata records for identity, dimensions, axes, units, source locators and lineage. Keep large numeric arrays in suitable files/containers (CSV/Parquet for tables; HDF5/NeXus/NetCDF or modality-native containers where appropriate). Avoid copying large arrays into JSON records or prompts.

Each axis/column should distinguish:

- source label and source unit;
- canonical semantic role;
- normalized unit, if a safe conversion exists;
- data type and dimension;
- coordinate/axis role;
- conversion provenance.

Use a unit library such as Pint behind a narrow unit-service interface, subject to dependency and license review. Unknown or ambiguous units remain unknown; never guess.

## 5. Adapter, parser and analysis contracts

These are three distinct extension points.

### 5.1 Format descriptor

A format descriptor declares:

- stable `format_id` and schema version;
- signatures, extensions and content-detection rules;
- vendor/product and format-version scope;
- candidate reader IDs;
- known limitations and required sidecars;
- validation status and fixture references.

Detection returns ranked candidates and reasons. A tie or low-confidence match produces an `ambiguous` state and asks for clarification or a neutral export.

### 5.2 Reader adapter

A reader adapter declares:

- `adapter_id`, semantic version and supported format variants;
- dependency / executable availability and compatible version range;
- input file and sidecar requirements;
- deterministic configuration schema;
- output artifacts, metadata and source locators;
- return code, parse status, warnings and undecoded fields;
- parser assurance and fixture coverage.

Required parse states: `parsed`, `partial`, `failed`, `unsupported`, `ambiguous`.

Assurance is separate: `unverified`, `structurally_validated`, `compared_with_reference`, `vendor_verified`, `not_applicable`. Assurance must be evidence-based and must not be promoted by merely passing a schema check.

Adapters run in a task-scoped derived directory, preserve original inputs and emit one attributable result per input file. Optional adapters must be importable only when requested.

### 5.3 Analysis operation

An operation declares:

- stable `operation_id`, version and modality/family;
- input/output data contracts and schema versions;
- parameters with defaults, required fields, bounds and units;
- dependency requirements and supported versions;
- deterministic / stochastic behavior and random seed policy;
- method reference or algorithm provenance;
- assumptions, exclusions and limitations;
- QC outputs and expected invariants.

Readers and operations are independent: one reader can feed multiple operations, and one operation can consume datasets produced by different readers.

### 5.4 Plugin loading

Recommended first implementation: Python entry points (for example, a dedicated `data_analysis.adapters` group and `data_analysis.operations` group) plus built-in registry metadata.

Do not execute arbitrary plugin code just because a package is installed. Discovery is separate from invocation. Each plugin must be explicitly selected by routing policy or user configuration. Provide a built-in adapter path for core functionality and a subprocess/CLI adapter for tools that should not share the Python environment.

Do not create a remote plugin marketplace or microservice architecture in v2.

## 6. Workflow runtime

### 6.1 Why YAML alone is insufficient

The current workflow YAML describes intended order and triggers, but it is not yet a full execution engine. The runtime needs a validated DAG representation and persistent task state.

### 6.2 Minimal runtime requirements

- validate unique task IDs, dependencies and acyclic graph;
- resolve explicit inputs and declared outputs;
- execute ready tasks in deterministic topological order (parallelism is optional and off by default);
- task states: `pending`, `ready`, `running`, `completed`, `partial`, `failed`, `skipped`, `cancelled`, `stale`;
- record attempts, start/end, exit status, logs, warnings and output hashes;
- support fail-fast or continue-independent-branches policy;
- resume from completed valid tasks;
- rerun only tasks whose inputs/configuration/dependencies changed;
- mark downstream results stale when upstream content changes;
- permit explicit force-rerun and cache bypass;
- never treat a cached result as scientific approval.

### 6.3 Cache key and invalidation

A task cache key should include:

`input content hashes + operation/adapter ID and version + canonical config + schema version + relevant dependency versions + execution-affecting environment`.

Exclude irrelevant environment details that do not affect outputs, but record the full environment separately for audit. Verify cached output existence and hashes before reuse. If dependency version cannot be determined, disable cache reuse for that task rather than guessing.

### 6.4 Persistence choice

Start with local project-scoped SQLite for workflow/task indexes and relationship queries, while retaining portable JSON/JSONL records and files as the durable interchange layer. SQLite is a rebuildable index, not the only copy of scientific truth. Provide schema versioning, migrations, backup/export and corruption recovery.

Do not introduce PostgreSQL, Redis, Celery, Kubernetes or a distributed scheduler until a concrete multi-user or scale requirement exists.

## 7. QC, analysis and scientific-use decisions

QC is a collection of named, modality-aware checks. Each result should include:

- check ID and version;
- scope and target IDs;
- observed value(s), expected range or rule;
- severity (`info`, `warning`, `error`);
- status (`pass`, `warn`, `fail`, `not_assessed`, `not_applicable`);
- evidence/source locator;
- method limitations and suggested next check.

QC must be separated from decisions. An error does not automatically delete a point or exclude a dataset. The current independent states for parse, quality, eligibility and use should remain.

Analysis defaults must remain conservative. Every transformation is an explicit operation with a new output. A QC operation may calculate diagnostic quantities without modifying source data.

## 8. Specialist ecosystem and proposed integration policy

The following is a shortlist for evaluation, not a statement that integration or compatibility has already been proven.

| Domain | Candidate ecosystem | Proposed role | Initial decision |
|---|---|---|---|
| EIS | impedance.py | routine impedance processing, circuit fitting and plots | evaluate as primary EIS backend; retain current parser only as a narrow fallback until parity is demonstrated |
| EIS advanced | PyEIS | alternative circuit/QC capabilities | evaluate selected methods; do not add as a mandatory dependency |
| DRT | pyDRTtools | regularized DRT and uncertainty-related methods | optional backend; only after method and license review |
| XAS/XANES/EXAFS | xraylarch | specialist XAS processing and analysis | preferred candidate backend |
| XRD vendor parsing | NOMAD Measurements parsers | vendor-specific file parsing | evaluate per format/version and fixture |
| XRD / materials | xrayutilities, pymatgen | reciprocal-space and structure/material calculations | use only for matching scientific tasks, not generic file intake |
| Battery cycling | cellpy, BEEP, PyProBE | instrument data import and cycle analysis | evaluate against actual user file formats and maintained APIs |
| Electrochemistry general | ixdat, yadg | acquisition/data conversion and provenance-oriented interchange | evaluate for compatible instrument formats |
| Units | Pint | unit parsing/conversion | likely shared dependency behind unit service |
| Multidimensional arrays | xarray, h5py | dimension-aware data access | optional, based on actual formats and size |
| FAIR container standards | NeXus / NXmx / application definitions | interoperable scientific data representation | adopt compatible concepts and parsers selectively |
| Workflow/provenance reference | AiiDA, NOMAD | design reference | borrow concepts; do not embed full platforms in v2 |

### 8.1 Integration selection gates

Before adding a dependency, record:

1. canonical upstream repository and release;
2. latest release and recent maintenance evidence;
3. license of the exact release and transitive dependencies;
4. supported Python versions and operating systems;
5. supported formats and format versions;
6. Python API/CLI stability and documented examples;
7. ability to preserve native metadata and source locators;
8. numerical validation evidence and known limitations;
9. install size, runtime and optional dependency impact;
10. fallback behavior and migration cost.

Do not copy source code from a third-party project until its license and attribution requirements have been checked. Prefer a declared dependency or isolated subprocess invocation. A repository's default branch license is not sufficient proof for every vendored file or dependency.

### 8.2 License policy

The repository currently needs an explicit project license decision before external reuse/distribution is promoted. Do not assume that a dependency's license automatically determines the repository license. Create a dependency/license inventory (including transitive and optional dependencies), preserve notices, and obtain the maintainer's explicit choice of project license before adding a LICENSE file. No license is selected by this design document.

## 9. Modality integration plans

### 9.1 Battery cycling

First determine the actual instrument/export formats in the user's target projects. Evaluate cellpy, BEEP and PyProBE against those files, not feature lists alone.

Adapter outputs should preserve raw cycle/time series and include explicit mappings for time, current, voltage, capacity, cycle index, step index, charge/discharge mode and units. Derived cycle metrics must retain their source row/segment locators and segmentation parameters. Distinguish instrument cycle, protocol step, charge/discharge segment and analysis-defined cycle.

### 9.2 EIS

Keep the existing EIS parser and canonical spectrum as a conservative interchange layer. Evaluate impedance.py for standard processing and equivalent-circuit fitting. Evaluate PyEIS only for specific methods that are demonstrably useful and compatible. Treat DRT and Kramers–Kronig checks as optional, separately configured analyses with method, regularization/selection settings, diagnostics and limitations.

Do not automatically select an equivalent circuit or claim physical uniqueness from a low residual. Compare backend outputs on synthetic standards and public/reference spectra before replacing current functionality.

### 9.3 XAS

Use Larch as the preferred candidate for specialist XAS processing. Keep Data_analysis responsible for intake, explicit normalization windows/configuration, source-to-output lineage, batch orchestration and evidence packaging. Preserve native XDI/Athena metadata and record Larch version and processing parameters.

### 9.4 XRD

Separate vendor parsing from diffraction analysis. Evaluate NOMAD Measurements per vendor format and version. Evaluate xrayutilities and pymatgen only for the scientific tasks they actually support. Preserve raw scans and metadata; make background handling, peak detection, fitting, phase matching and structural interpretation separate operations.

## 10. Testing and validation strategy

Three independent validation tiers are required.

### Tier A — synthetic regression tests

- schema and contract validation;
- deterministic behavior and numeric invariants;
- malformed, ambiguous and truncated inputs;
- unit conversion and dimension errors;
- cache hit/miss/invalidation;
- workflow dependency, retry, resume and partial failure;
- path traversal and source immutability;
- plugin discovery without accidental execution.

### Tier B — public/reference fixtures

For each adapter and operation, store a small redistributable fixture or a download recipe with pinned checksum, license/attribution and expected outputs. Compare against documented reference results or a second independent implementation where feasible. Do not place unlicensed vendor samples in the repository.

### Tier C — real instrument validation

Maintain a private validation manifest outside the public code repository. Record instrument, software version, file format/version, fixture hash, expected vendor-export comparison, metadata coverage, known limitations and reviewer/date. A feature remains `candidate` or `not_sample_validated` until this tier is completed.

CI must distinguish:
- test collection failure;
- dependency installation failure;
- runner allocation failure;
- test assertion failure;
- skipped optional tests.

A workflow with no allocated runner and no executed steps is **not tested**, not a code failure and not a passing test.

## 11. Migration plan from current repository

Migration must be incremental and backward-compatible. Do not rewrite all modules at once.

| Phase | Work | Exit criteria | Must not start before |
|---|---|---|---|
| M0 Audit | module inventory, dependency/license audit, CLI/API map, status truth audit | every current module classified keep/refactor/wrap/replace/deprecate | none |
| M1 Contracts | formal adapter/operation/task contracts and schema tests | at least one built-in and one optional adapter pass the same contract tests | M0 |
| M2 Runtime | DAG validation, task state store, logs, cache, resume/stale logic | synthetic end-to-end workflow passes; old direct CLIs still work | M1 |
| M3 Canonical model | relationship records, observation locators, unit service and migration strategy | old evidence packages remain readable; round-trip fixtures pass | M1; may overlap M2 design |
| M4 Integrations | battery, EIS, XAS, XRD adapters in that priority order | each backend passes Tier A/B and is clearly labeled for Tier C status | M1-M3 stable enough |
| M5 Cross-modal | qualified relations, pairing/replicate semantics, cross-modal summaries | no inferred matches; incomplete links are explicit | M3 |
| M6 Paper-agent interface | stable evidence package API and versioned interchange | paper-agent can consume selected evidence without raw-data reparse | M3-M5 |
| M7 Release hardening | docs, packaging, license decision, CI reliability and compatibility matrix | reproducible install and documented support matrix | prior phases |

### Current module disposition (provisional)

| Existing area | Disposition | Reason |
|---|---|---|
| inventory / registration | keep and harden | core custody capability |
| artifact and dataset schemas | keep, evolve compatibly | useful stable foundation |
| provenance and evidence package | keep, strengthen IDs/relationships | core differentiator |
| format/readers/operations registries | keep as metadata; add real plugin contracts | existing separation is valuable |
| direct CLI commands | keep as stable user-facing interfaces | useful for local/script-first operation |
| current XRD/XAS/EIS implementations | preserve as baselines; compare against specialist backends before replacement | avoid regression and premature deletion |
| crossmodal exact-key linking | keep as conservative baseline; extend with qualified relationship records | safe behavior should not be lost |
| YAML workflow | keep as declarative workflow input; add runtime semantics | current file describes intent, not full execution |
| evidence summaries | keep; version their schema and add richer source locators | essential LLM boundary |

This table is a design disposition, not authorization to delete or rewrite modules.

## 12. Proposed repository organization

The layout below is a target, not a requirement for a one-shot directory move.

```text
src/data_analysis/
  core/
    models/             # artifact, dataset, sample, run, observation, relation
    contracts/          # adapter, operation, task contracts
    provenance/         # append-only events, hashes, lineage
    units/              # unit parsing/conversion facade
    workflow/           # DAG validation, runtime, cache, task store
  intake/
    inventory/
    detection/
  adapters/
    builtin/
    optional/
    cli/
  operations/
    generic/
    battery/
    eis/
    xrd/
    xas/
  qc/
  evidence/
  crossmodal/
  cli/
schemas/
registries/
workflows/
docs/
tests/
  contracts/
  synthetic/
  reference/
```

Avoid moving files until import paths, CLI entry points, compatibility and tests have a concrete migration plan. A modular package can be achieved gradually without a disruptive repository restructure.

## 13. Release and compatibility policy

- Version schemas independently from package version.
- Treat changes to required fields, semantics or units as schema-breaking changes.
- Keep explicit migration functions for persisted records.
- Pin tested optional dependency ranges; avoid unbounded latest-version assumptions.
- Publish a compatibility matrix by Python version, OS, adapter and backend version.
- Mark capability state as `implemented`, `synthetic_tested`, `reference_tested`, `real_sample_validated`, `candidate`, `planned` or `deprecated`.
- Do not use one generic `implemented` label to imply all validation tiers passed.

## 14. Immediate next actions

The next engineering work should follow this order:

1. Complete a repository-wide inventory of Python modules, CLI commands, schemas, tests, registries and duplicated logic.
2. Build a dependency and license matrix for the short-listed external projects, using exact upstream releases and APIs.
3. Write formal v2 adapter, operation, relationship and task-run schemas/contracts.
4. Add contract tests around the current parsers before changing their internals.
5. Prototype one external adapter end-to-end (EIS with impedance.py is a suitable pilot) without removing the current implementation.
6. Implement the minimal DAG runtime only after contracts are stable.
7. Validate against private real instrument files before changing support claims.

No DRT, advanced fitting, broad new instrument support or large refactor should be started ahead of these foundation steps.

## 15. Open decisions requiring maintainer input

These are deliberately not guessed:

- repository license;
- whether SQLite is acceptable as a rebuildable local index (recommended default);
- which battery instrument/export formats are highest priority;
- which real EIS/XRD/XAS sample files are available for private validation;
- whether optional specialist tools may be invoked as external CLI processes when Python dependency conflicts occur.

Until decided, use conservative defaults and keep the design reversible.
